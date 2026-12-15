import makeWASocket, {
  DisconnectReason,
  useMultiFileAuthState,
} from '@whiskeysockets/baileys';

import { fileURLToPath } from 'node:url';

import qrcode from 'qrcode-terminal';

// Pasta da sessao, ao lado deste arquivo: nao depende de onde o node foi
// chamado. Outra pasta seria outra sessao, com QR novo.
const PASTA_AUTH = fileURLToPath(new URL('./auth', import.meta.url));

// Codigos em que reconectar nao resolve
const SEM_RECONEXAO = {
  [DisconnectReason.loggedOut]:
    'O WhatsApp removeu este aparelho. Apague a pasta whatsapp-bot/auth e leia o QR de novo.',
  [DisconnectReason.connectionReplaced]:
    'Outra instancia do bot assumiu esta sessao. Mantenha so uma ligada.',
  [DisconnectReason.forbidden]: 'O WhatsApp recusou a conexao desta conta.',
  [DisconnectReason.multideviceMismatch]:
    'A conta nao aceita aparelhos conectados.',
};

// Espera antes de reconectar: dobra a cada queda seguida, ate o teto
const ESPERA_INICIAL = 3_000;
const ESPERA_MAXIMA = 60_000;
let espera = ESPERA_INICIAL;

// Reconexao ja agendada: duas abririam dois sockets na mesma sessao
let reconexao = null;

function reconectar(atraso) {
  if (reconexao) return;

  reconexao = setTimeout(() => {
    reconexao = null;
    iniciarBot().catch((erro) => {
      console.error('Erro ao reconectar:', erro);
      reconectar(proximaEspera());
    });
  }, atraso);
}

function proximaEspera() {
  const atual = espera;
  espera = Math.min(espera * 2, ESPERA_MAXIMA);
  return atual;
}

// Le o .env da raiz do projeto, o mesmo da API. Sem o arquivo, segue com
// as variaveis do ambiente.
try {
  process.loadEnvFile(new URL('../.env', import.meta.url));
} catch {}

// Endereco da API que executa os agentes de IA
const API_AGENTE = process.env.API_AGENTE ?? 'http://localhost:8000/agente';

// Chave que a API exige no /agente
const API_KEY = (process.env.API_KEY ?? '').trim();

if (!API_KEY) {
  console.warn('API_KEY nao definida no .env: a API vai recusar os pedidos.');
}

// Quanto esperar pela API antes de desistir. Sem isso o bot espera para
// sempre, e o grupo fica preso no "ainda estou analisando".
const TIMEOUT_API = 600_000;

// Unico comando: a API decide qual agente atende
const COMANDO = '!cuidador';

// Resposta ao !cuidador sem texto, sem chamar a API
const USO =
  'Oi! Eu ajudo a organizar os compromissos de cuidado da pessoa idosa e ' +
  'respondo dúvidas sobre o cuidado e a agenda dela.\n\n' +
  'Escreva a mensagem depois do *!cuidador*. Por exemplo:\n' +
  '• !cuidador a vó tem consulta no cardiologista quinta às 15h\n' +
  '• !cuidador eu levo ela\n' +
  '• !cuidador quando é a consulta?\n' +
  '• !cuidador como prevenir quedas em casa?\n\n' +
  'As respostas sobre cuidado vêm do Guia do Cuidador e não substituem a ' +
  'avaliação de um profissional de saúde.';

// Tira acento para variantes acentuadas do comando valerem igual
function semAcento(texto) {
  return texto.normalize('NFD').replace(/[̀-ͯ]/g, '');
}

// Separa o comando do resto da mensagem
function lerComando(conteudo) {
  const [primeira, ...resto] = conteudo.trim().split(/\s+/);
  const comando = semAcento(primeira).toLowerCase();

  return { comando, texto: resto.join(' ').trim() };
}

// Uma fila por grupo: mensagens do mesmo grupo sao atendidas na ordem de
// chegada ("eu levo ela" depois da consulta); grupos diferentes, em paralelo
const filas = new Map();

// Pendentes por grupo; acima disso a mensagem nao entra na fila
const LIMITE_FILA = 5;

// Devolve false se a fila do grupo estiver cheia
function enfileirar(grupo, tarefa) {
  const fila = filas.get(grupo) ?? { pendentes: 0, ultima: Promise.resolve() };

  if (fila.pendentes >= LIMITE_FILA) return false;

  fila.pendentes++;
  fila.ultima = fila.ultima
    .then(tarefa)
    .catch((erro) => console.error('Erro na fila do grupo:', erro))
    .finally(() => {
      fila.pendentes--;
      if (fila.pendentes === 0) filas.delete(grupo);
    });

  filas.set(grupo, fila);
  return true;
}

// Hora em que o processo ligou, em segundos. Nao muda ao reconectar.
const INICIO = Math.floor(Date.now() / 1000);

// Responde tambem as mensagens do proprio numero, para testar sozinho
const RESPONDER_PROPRIAS = process.env.RESPONDER_PROPRIAS === '1';

// Com DEBUG_BOT=1 registra o estado da conexao e os metadados de cada
// evento recebido, antes dos descartes. So metadados: nenhum conteudo de
// mensagem vai para o log.
const DEBUG_BOT = process.env.DEBUG_BOT === '1';

// Algumas mensagens chegam embrulhadas (mensagens temporarias,
// visualizacao unica), entao desembrulha antes de ler o texto
function extrairTexto(message) {
  if (!message) return '';

  const interno =
    message.ephemeralMessage?.message ??
    message.viewOnceMessage?.message ??
    message.viewOnceMessageV2?.message ??
    message.documentWithCaptionMessage?.message;

  if (interno) return extrairTexto(interno);

  return message.conversation ?? message.extendedTextMessage?.text ?? '';
}

// Envia a mensagem para a API e devolve a resposta dos agentes.
// A data serve de referencia para "amanha", "quinta-feira" e afins.
// O grupo vai junto: e ele que separa o compromisso de uma familia do de
// outra, e o que liga "eu levo ela" a consulta combinada antes.
async function consultarAgente(mensagem, dataMensagem, grupo, autor, autorId) {
  const resposta = await fetch(API_AGENTE, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Authorization: `Bearer ${API_KEY}`,
    },
    body: JSON.stringify({
      mensagem,
      data_mensagem: dataMensagem,
      grupo,
      autor,
      autor_id: autorId,
    }),
    signal: AbortSignal.timeout(TIMEOUT_API),
  });

  if (!resposta.ok) {
    throw new Error(`API respondeu ${resposta.status}`);
  }

  const dados = await resposta.json();
  return dados.resposta;
}

async function iniciarBot() {
  // Salva a autenticação do WhatsApp
  const { state, saveCreds } = await useMultiFileAuthState(PASTA_AUTH);

  // Cria a conexão com o WhatsApp. A versao do WhatsApp Web e a que vem com
  // o Baileys: uma mais nova que a lib derruba a sessao.
  const bot = makeWASocket({
    auth: state,
  });

  // Atualiza as credenciais
  bot.ev.on('creds.update', saveCreds);

  // Monitora o estado da conexão
  bot.ev.on('connection.update', (update) => {
    const { connection, qr, lastDisconnect } = update;

    if (DEBUG_BOT) {
      console.log(
        '[debug] connection.update:',
        connection ?? '(sem mudanca)',
        '| qr:',
        qr ? 'sim' : 'nao',
        '| statusCode:',
        lastDisconnect?.error?.output?.statusCode ?? '-',
      );
    }

    if (qr) {
      qrcode.generate(qr, { small: true });
    }

    if (connection === 'open') {
      console.log('Bot conectado ao WhatsApp!');
      espera = ESPERA_INICIAL;
    }

    if (connection === 'close') {
      const status = lastDisconnect?.error?.output?.statusCode;

      // So o codigo: e ele que diz por que a conexao caiu
      console.log('Conexao fechada. Codigo:', status ?? 'desconhecido');

      if (SEM_RECONEXAO[status]) {
        console.error(SEM_RECONEXAO[status]);
        process.exitCode = 1;
        return;
      }

      // Logo depois de ler o QR o WhatsApp pede reinicio: reconecta na hora
      const atraso =
        status === DisconnectReason.restartRequired ? 0 : proximaEspera();

      console.log(`Reconectando em ${atraso / 1000}s...`);
      reconectar(atraso);
    }
  });

  // Escuta novas mensagens
  bot.ev.on('messages.upsert', async ({ messages, type }) => {
    // Antes de qualquer descarte: e aqui que se ve se a mensagem chegou
    if (DEBUG_BOT) {
      for (const msg of messages) {
        console.log(
          '[debug] upsert | type:',
          type,
          '| fromMe:',
          msg.key.fromMe === true,
          '| jid:',
          msg.key.remoteJid,
          '| tem texto:',
          extrairTexto(msg.message).length > 0,
        );
      }
    }

    if (type !== 'notify' && type !== 'append') return;

    for (const msg of messages) {
      // Logo depois de ligar, ate mensagem nova chega como 'append'. Anterior
      // ao bot ligar e historico: nao atende, para nao repetir comando antigo
      if (type === 'append' && Number(msg.messageTimestamp) < INICIO) continue;

      // Ignora mensagens enviadas pelo próprio bot
      if (msg.key.fromMe && !RESPONDER_PROPRIAS) continue;

      const grupo = msg.key.remoteJid;

      // Processa apenas mensagens de grupos
      if (!grupo?.endsWith('@g.us')) continue;

      const conteudo = extrairTexto(msg.message).trim();

      // Conversa comum nao e processada, para nao mandar o grupo inteiro
      // para a API
      if (!conteudo.startsWith('!')) continue;

      const { comando, texto: pedido } = lerComando(conteudo);

      // Outros comandos com ! sao ignorados
      if (comando !== COMANDO) continue;

      // Registra apenas o grupo e o comando. Conteudo de mensagem nao vai
      // para o log: pode conter dados de saude e outros dados pessoais.
      console.log('ID do grupo:', grupo, '| comando:', comando);

      // Sem texto: responde aqui mesmo, sem depender da API
      if (!pedido) {
        try {
          await bot.sendMessage(grupo, { text: USO });
        } catch (erro) {
          console.error('Erro ao responder:', erro);
        }
        continue;
      }

      // Data em que a mensagem chegou, referencia para datas relativas
      const dataMensagem = new Date(
        (Number(msg.messageTimestamp) || Math.floor(Date.now() / 1000)) * 1000,
      )
        .toLocaleDateString('sv-SE', { timeZone: 'America/Sao_Paulo' });

      // Nome de quem escreveu. E o que permite resolver "eu levo ela":
      // sem ele, "eu" nao identifica ninguem e o responsavel fica nulo.
      const autor = msg.pushName ?? null;

      // Id de quem escreveu: identifica o cuidador mesmo se ele trocar o nome
      const autorId = idDoAutor(msg);

      // Nao espera a resposta: a proxima mensagem ja entra na fila
      const entrou = enfileirar(grupo, () =>
        atender(bot, grupo, pedido, dataMensagem, autor, autorId),
      );

      if (!entrou) {
        await bot.sendMessage(grupo, {
          text: 'Muitas mensagens esperando resposta neste grupo. Aguarde as respostas e envie de novo.',
        });
      }
    }
  });
}

// Id do participante no WhatsApp. Prefere o LID: nao muda e nao expoe o telefone.
function idDoAutor(msg) {
  const ids = [msg.key.participant, msg.key.participantAlt].filter(Boolean);
  return ids.find((id) => id.endsWith('@lid')) ?? ids[0] ?? null;
}

// Chama a API e publica a resposta no grupo. Roda dentro da fila do grupo.
async function atender(bot, grupo, pedido, dataMensagem, autor, autorId) {
  try {
    // Os agentes levam alguns segundos, entao mostra "digitando"
    await bot.sendPresenceUpdate('composing', grupo);

    const resposta = await consultarAgente(pedido, dataMensagem, grupo, autor, autorId);

    await bot.sendMessage(grupo, { text: resposta });
  } catch (erro) {
    console.error('Erro ao consultar o agente:', erro);

    await bot.sendMessage(grupo, {
      text:
        erro.name === 'TimeoutError'
          ? 'A analise demorou demais e foi cancelada. Tente de novo em instantes.'
          : 'Nao consegui analisar a mensagem agora. Tente de novo em instantes.',
    });
  } finally {
    await bot.sendPresenceUpdate('paused', grupo);
  }
}

iniciarBot().catch(console.error);
