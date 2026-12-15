# Arquitetura dos agentes

Como o sistema funciona por dentro. A visão do produto está no [`CLAUDE.md`](../CLAUDE.md); o plano que levou a esta arquitetura, em [`PLANO-REFATORACAO.md`](PLANO-REFATORACAO.md); a integração com o Google, em [`GOOGLE-CALENDAR.md`](GOOGLE-CALENDAR.md).

---

## 1. Visão geral

Uma aplicação Python (FastAPI) com módulos por responsabilidade — um **monólito modular**. Três agentes de IA, orquestrados pelo LangGraph no mesmo processo, colaboram pelo **estado do grafo**: nenhum agente chama outro, e não há API interna entre eles.

| Agente | Papel | Tools | Escreve? |
| --- | --- | --- | --- |
| **Roteador** | Decide qual agente atende a mensagem | nenhuma | não |
| **Secretário** | Registra, completa, altera e cancela compromissos | `agenda`, `consultar_agenda` | **sim, o único** |
| **Especialista** | Responde dúvidas de cuidado (Guia do Cuidador) e perguntas sobre a agenda | `pega_contexto`, `consultar_agenda` | não |

Corresponde ao diagrama C4 de componentes (25/11/2026): Bot WhatsApp → Sistema multiagente (Roteador, Secretário, Especialista) → Agenda do Idoso (banco), RAG (Guia) e Sistema de agendamento (Google Calendar).

```text
WhatsApp ──► bot.js ──POST /agente──► routes/agente.py ──► graph/grafo.py
                                                              │
                                                         [ Roteador ]
                                       ┌──────────────────────┼──────────────────────┐
                                       ▼                      ▼                      ▼
                                 [ Secretário ]        [ Especialista ]         esclarecer
                                  tool agenda           Guia + agenda           (texto fixo)
                                       │                      │                      │
                         gravou novo? ─┤                      │                      │
                                       ▼                      │                      │
                                   preparos ──────────────────┤                      │
                              (Especialista, 1x)              ▼                      ▼
                                                            limpar ──► resposta ao grupo
```

**Princípio:** a LLM decide e redige; **código decide se pode**. Toda escrita no banco e no Google passa por validação determinística, e nenhuma resposta afirma que gravou algo sem a tool confirmar.

---

## 2. O caminho de uma mensagem

1. Alguém escreve no grupo `!cuidador <mensagem>`. Mensagem sem `!cuidador` não chega à API.
2. O `bot.js` tira o prefixo e envia `{mensagem, data_mensagem, grupo, autor, autor_id}` para `POST /agente`, com a `API_KEY` no header `Authorization: Bearer` (`autor_id` é o id do participante no WhatsApp, de preferência o LID). Sem a chave certa a API responde 401 e nada é processado. `!cuidador` sem texto é respondido pelo próprio bot, com exemplos de uso.
3. `processar()` (`app/graph/grafo.py`) roda o grafo com `thread_id` = JID do grupo. O checkpointer devolve o estado daquele grupo: compromissos em aberto (um por cuidador) e histórico.
4. O **Roteador** escolhe a rota. O agente escolhido responde.
5. Se o Secretário **criou** um compromisso, o grafo passa uma vez pelo **preparos**.
6. `limpar` guarda a troca no histórico e descarta o texto cru.
7. Se um compromisso foi gravado e nenhum outro ficou em aberto no grupo, o thread do grupo é apagado (a próxima mensagem começa do zero).
8. A API devolve `{resposta, compromisso, faltantes, rota}`; o bot publica a resposta no grupo.

O log do terminal mostra só metadados: rota, campos faltantes, se encerrou, se a agenda gravou e se houve preparo. Conteúdo só com `DEBUG_AGENTES=1`.

---

## 3. Os agentes

Cada agente é **uma função** em `app/agents/`, que recebe só os parâmetros de que precisa. O nó do grafo tira esses campos do estado, chama a função e grava o retorno. Dentro da função: chamada à LLM (com tools, se tiver), validação da resposta e nova tentativa, até `MAX_TENTATIVAS = 3`.

### 3.1 Roteador — `app/agents/roteador.py`

`roteador(mensagem, historico, compromisso_em_aberto, pendente) -> {"rota"}`

- Recebe o mínimo: a mensagem, as **últimas 4 falas** e dois sinais (há compromisso em aberto? há pergunta de remarcação esperando resposta?). Não recebe a agenda nem dados do compromisso.
- Responde uma palavra: `secretario`, `especialista` ou `esclarecer`.
- **Guardrail `validar_rota`:** a saída precisa citar exatamente uma rota válida (acento e caixa não importam). Fora disso, nova tentativa; esgotadas, `esclarecer`.
- **Sem LLM (`rota_direta`):** mensagem vazia ou só cumprimento ("oi", "bom dia", "obrigada") vai para `esclarecer`; com pergunta de remarcação pendente, "sim, foi remarcado" ou "não, é outro" vai para o Secretário (a mesma regex que ele usa); com compromisso em aberto, "eu levo ela" ou "pode deixar" também. Mensagem com `?` sempre vai à LLM. Economiza uma chamada nas respostas mais comuns do fluxo.
- A saída é um enum, não texto livre: uma mensagem do grupo não consegue "mandar" o Roteador fazer outra coisa. E rota errada não gera escrita — só o Secretário escreve, atrás dos guardrails.

Avaliação com mensagens rotuladas: `scripts/avaliar_roteador.py` (§9).

### 3.2 Secretário — `app/agents/secretario.py`

`secretario(mensagem, grupo_id, autor, autor_id, data_mensagem, historico, abertos) -> {resposta, abertos, compromisso, pendente, encerrado, gravacao, recem_gravado}`

Uma chamada de LLM com tools. O modelo lê a mensagem e chama `agenda(acao="registrar", ...)` **só com os dados que esta mensagem traz** — o que ela não informa vai nulo. A tool faz, em código, o resto (§5.1). O modelo redige a resposta a partir do que a tool devolveu.

- **Um compromisso em aberto por cuidador:** `abertos` guarda um por quem anunciou (chave `autor_id`). Em qual deles a mensagem entra é decidido em código (`escolher_vaga`), não pela LLM: o de quem escreveu; sem ele, quem só responde ("eu levo", "às 16h") completa o de outra pessoa. Se a mensagem cabe em mais de um, a resposta é fixa e pergunta qual (`RESPOSTA_QUAL`).

- **Datas relativas:** o prompt leva a data da mensagem com o dia da semana (`2026-11-17, terca-feira`), base para "quinta" e "amanhã". A data por extenso vem pronta da tool: o modelo copia, não calcula.
- **Quem é "eu":** o nome de quem escreveu vem no prompt. "Eu levo ela" vira `responsavel = autor`; "fulano leva ela" escrito por outra pessoa fica nulo — quem não falou não é comprometido.
- **Conflito:** se a tool detecta que a mensagem contradiz o combinado, a resposta ao grupo é **fixa** (`RESPOSTA_CONFLITO`), não da LLM.
- **Horário ocupado:** se a agenda do responsável já tem outro compromisso no horário, a resposta é **fixa** (`RESPOSTA_OCUPADO`): diz que quem está ocupado é o responsável, sem dizer qual é o outro compromisso, e pergunta outro dia, horário ou acompanhante.
- **Link do Google Calendar:** quando a tool gera o link de autorização, o código o acrescenta à resposta (§6.1). A LLM só avisa que o Google não foi atualizado.
- **Confirmação de remarcação:** com uma pergunta pendente, "sim, foi remarcado" / "não, é outro" é decidido por regex **antes** da LLM.
- **Alterar ou cancelar gravado:** usa `consultar_agenda` para achar o id e `agenda(acao="alterar" | "deletar")`.
- **Fora de escopo** (conversa, compromisso que não é de cuidado): responde sem chamar tool.
- **Guardrail `validar_resposta`:** reprova resposta vazia, afirmação de gravação (agendei, marcado, registrado...), de cancelamento (cancelado, desmarcado) ou de alteração (alterado, remarquei) **sem a tool ter confirmado essa operação**, "AVISO:" copiado e id interno exposto. O que foi confirmado (`gravou`, `confirmadas`) vem da tool, não do texto da LLM; "não foi cancelado" não conta como afirmação.
- **Dia da semana:** a LLM converte "sexta" em data; `conferir_dia_da_semana` (`app/tools/agenda.py`) recusa a gravação ou alteração quando a mensagem cita um único dia da semana e a data cai em outro, e devolve a data certa mais próxima como dica.
- **Pedido de mudança sem compromisso em aberto** ("a consulta mudou", "cancela a de sexta"): o prompt recebe os 5 próximos compromissos gravados do grupo, com id, para a LLM não depender de chamar `consultar_agenda`. Só nesse caso, decidido por regex (`PEDE_MUDANCA`).

### 3.3 Especialista — `app/agents/especialista.py`

`especialista(mensagem, grupo_id, historico, compromisso, data_mensagem) -> {resposta}`

Responde perguntas — sobre o cuidado da pessoa idosa ou sobre a agenda dela. Só lê. A LLM escolhe a fonte: `pega_contexto` (Guia do Cuidador) ou `consultar_agenda` (compromissos gravados). O prompt leva o compromisso em aberto, a data de hoje com o dia da semana (base para "este mês", "semana que vem") e os nomes das pessoas idosas cadastradas no grupo.

**O guardrail depende da fonte usada**, decidido em código:

| Fonte usada | Guardrail |
| --- | --- |
| Guia | `validar_orientacao`: cita a página ou admite "não sei"; sem dose, sem prescrição |
| Agenda / compromisso em aberto | `validar_andamento`: não inventa data nem horário que o compromisso não tem; só diz "marcada" se `consultar_agenda` achou o registro |
| Guia e agenda | os dois guardrails acima |
| Nenhuma, mesmo com compromisso em aberto | reprovado: a resposta veio da memória do modelo |
| Qualquer | dose e prescrição de medicamento são barradas sempre |

A correção recebe a conversa inteira, com os trechos já buscados: pode reescrever sem buscar de novo, e as fontes usadas valem para todas as tentativas.

### 3.4 Preparos — Secretário → Especialista

Depois que o Secretário **cria** um compromisso (não ao alterar, cancelar ou achar duplicata), o grafo chama `preparos(compromisso)` do Especialista **uma vez**:

- vai para o modelo **só tipo e especialidade** ("exame de cardiologia") — sem nome, data, local ou responsável;
- o texto só é acrescentado à resposta se usou o Guia, passou no `validar_orientacao` **e** cita a página: `Segundo o Guia do Cuidador: ...`;
- "não sei", resposta sem Guia ou qualquer erro: a confirmação do Secretário segue intacta;
- o fluxo é de mão única (`secretario → preparos → limpar`): o Especialista não volta ao Secretário.

Log: `preparos: acrescentado` ou `preparos: nenhum`.

---

## 4. Grafo e estado

### 4.1 Grafo — `app/graph/grafo.py`

| Nó | O que faz |
| --- | --- |
| `roteador` | chama o Roteador |
| `secretario` | chama o Secretário |
| `preparos` | busca preparo no Guia para o compromisso recém-criado |
| `especialista` | chama o Especialista |
| `esclarecer` | texto fixo, sem LLM: o que o assistente faz, com exemplos |
| `limpar` | guarda a troca no histórico, descarta o texto cru |

Arestas condicionais:

- `rumo_apos_roteador`: `secretario` | `especialista` | `esclarecer` (qualquer outro valor vira `esclarecer`);
- `rumo_apos_secretario`: `preparos` se há `recem_gravado`, senão `limpar`.

O grafo, o checkpointer e o cliente da LLM são criados na **primeira chamada**, não na importação: importar o projeto não exige `GROQ_API_KEY` nem cria arquivos.

### 4.2 Estado — `app/graph/estado.py`

| Campo | Persiste entre mensagens? | Para quê |
| --- | --- | --- |
| `mensagem`, `data_mensagem`, `autor`, `autor_id`, `grupo_id` | não | entrada |
| `rota` | não | decisão do Roteador |
| `abertos` | **sim** | compromissos em aberto, um por cuidador: `{compromisso, pendente, atualizado}`. `pendente` são dados que contradisseram o combinado, à espera de confirmação |
| `compromisso`, `pendente` | não | o compromisso em aberto que esta mensagem tocou |
| `encerrado` | não | gravou nesta mensagem |
| `historico` | **sim** | últimas 12 falas do grupo e do assistente |
| `gravacao` | não | último retorno da tool de agenda, para o log |
| `recem_gravado` | não | compromisso criado nesta mensagem; dispara os preparos |
| `resposta` | não | saída |

Campos de trabalho (rascunhos da LLM, erros, tentativas) são variáveis locais das funções dos agentes — não ficam no estado.

---

## 5. Tools

### 5.1 `agenda` — Secretário — `app/tools/agenda.py`

Criada por mensagem com `criar_ferramenta(situacao)`, ligada ao **grupo** e a **quem escreveu** (`grupo_id`, `autor`, `autor_id`). Toda escrita fica no grupo da mensagem. Três ações:

**`registrar`** — os dados que a mensagem traz:

1. **Valida** com o modelo `Compromisso` (Pydantic) e `problemas_de_formato`: data AAAA-MM-DD, não passada, existente; horário HH:MM.
2. **Responsável só pode ser quem escreveu:** um `responsavel` que não seja o nome do autor é recusado. O cuidador é identificado pelo id do WhatsApp (`autor_id`) e cadastrado na primeira vez.
3. **Identifica o idoso no grupo:** com um só cadastrado, "a vó" ou mensagem sem nome é ele; o nome é comparado sem acento, caixa ou tratamento ("Dona Helena" = "Helena"). Com dois ou mais e a mensagem ambígua, a pessoa idosa fica em falta.
4. **Funde** com o compromisso em aberto escolhido por `escolher_vaga` (§3.2) (`fundir`): campo informado entra, campo nulo preserva o anterior. Se a mensagem **contradiz** um campo já preenchido (`tipo`, `pessoa_idosa`, `especialidade`, `data`, `horario`, `local`), não funde: guarda em `pendente` e devolve o conflito. `tipo` e `especialidade` são comparados pela raiz (`equivalentes`): "cardiologia" e "cardiologista" não são conflito. `remarcacao=true` ou a confirmação do grupo aplicam a mudança.
5. **Faltam obrigatórios** (`tipo`, `pessoa_idosa`, `data`, `horario`)? Devolve o que falta; nada é gravado.
6. **Sem responsável confirmado?** Nada é gravado: o sistema não escolhe quem acompanha.
7. **Completo:** grava. Idoso ainda não cadastrado no grupo é criado aqui. Antes, consulta conflito de horário no Google Calendar do responsável; duplicata (mesmo grupo, tipo, idoso, data e horário ativo) não é gravada de novo. Horário ocupado: nada é gravado e o compromisso em aberto fica com `horario_recusado`; a data e o horário que o grupo mandar em seguida substituem os antigos sem virar contradição (os outros campos continuam protegidos).

O retorno traz o compromisso em texto, com a data já por extenso e sem ids internos.

**`alterar`** — compromisso já gravado **do grupo**, pelo id, com todos os campos. O responsável continua o mesmo ou passa a ser quem escreveu; um terceiro é recusado. Horário novo ocupado na agenda do responsável: nada muda. Reflete no Google (§6.1).

**`deletar`** — compromisso **do grupo**: marca `status = 'cancelado'` (a linha não é apagada) e apaga o evento no Google.

### 5.2 `consultar_agenda` — Secretário e Especialista — `app/tools/consultar_agenda.py`

Somente leitura e **só do grupo da mensagem** (`criar_consulta(grupo_id)`): lista compromissos ativos, com filtros opcionais por id, pessoa idosa, `data` (um dia) ou `de`/`ate` (período; os dois juntos com `data` são recusados).

- Sem data, período nem id, lista só de hoje em diante. Data passada é aceita na leitura ("quando foi a última consulta?").
- O nome da pessoa idosa é casado com o cadastro do grupo sem acento, caixa ou tratamento ("Dona Helena" acha Helena). Nome que não aponta um idoso só devolve os cadastrados, para o agente perguntar.

### 5.3 `pega_contexto` — Especialista — `app/tools/pega_contexto.py`

Busca os 4 trechos mais próximos no Guia do Cuidador e devolve cada um com `[Página N]`.

---

## 6. Integrações

### 6.1 Google Calendar — `app/integrations/calendario.py`

Cada cuidador autoriza a própria agenda (OAuth Web, `routes/oauth.py`, link `/autorizar?convite=<convite assinado>`, válido por 7 dias e só enquanto o cuidador não tem token); o token fica ligado ao `cuidador_id`. Token revogado no Google é apagado e o cuidador volta a receber o link. Criar, alterar e cancelar compromisso refletem no Google; conflito de horário é checado antes de criar ou mudar horário. Sem token, o banco é atualizado e o retorno da tool traz `AVISO: Google Calendar NAO foi atualizado` com o link de autorização. **O link chega ao grupo por código, não pela LLM:** a tool guarda o link no estado da mensagem (`link_autorizacao`) e o Secretário o acrescenta no fim da resposta (`AVISO_LINK`), sem duplicar se a LLM já o tiver escrito, inclusive na resposta de falha. Detalhes em [`GOOGLE-CALENDAR.md`](GOOGLE-CALENDAR.md).

### 6.2 Banco — `app/database/`

Modelo em [`banco.dbml`](banco.dbml) (abre no dbdiagram.io).

| Tabela | O que guarda |
| --- | --- |
| `grupos` | um registro por grupo do WhatsApp (`jid`) |
| `cuidadores` | quem participa e pode acompanhar, pelo id do WhatsApp (`whatsapp_id`, LID) |
| `idosos` | as pessoas idosas de cada grupo; cadastradas no primeiro compromisso |
| `compromissos` | os compromissos, ligados a grupo, idoso e cuidador responsável |
| `tokens_calendar` | o token do Google de cada cuidador |

| Arquivo | O que tem |
| --- | --- |
| `banco.py` | conexão e schema: SQLite em `dados/agenda.sqlite` por padrão; PostgreSQL se `DATABASE_URL` estiver definida. Banco no modelo anterior (nome em texto) tem as tabelas renomeadas para `*_legado`, sem apagar nada. |
| `grupos.py`, `cuidadores.py`, `idosos.py` | SQL de cada tabela (`obter_ou_criar`, `listar_do_grupo`) |
| `compromissos.py` | SQL da tabela `compromissos`, sempre filtrado pelo grupo; consultas trazem os nomes por JOIN |
| `tokens.py` | tokens do Google por `cuidador_id` |

### 6.3 Base de conhecimento — `app/rag/RAG.py`

Guia do Cuidador (PDF, 250 páginas, em `arquivos/`) → trechos de 1000 caracteres → embeddings `intfloat/multilingual-e5-base` **rodando na máquina** → índice em memória, salvo em `dados/indice_guia-<assinatura>.json`. Só a primeira subida monta o índice (alguns minutos na CPU); as seguintes carregam o arquivo. A assinatura vem do PDF e dos parâmetros dos trechos: mudou um deles, o índice é refeito. A API carrega o índice antes de atender: a primeira pergunta não espera.

### 6.4 WhatsApp — `whatsapp-bot/bot.js`

Bot em Node com Baileys. Comando único `!cuidador`. Usa a versão do WhatsApp Web que vem com o Baileys: anunciar uma mais nova que a lib derruba a sessão, então o que se atualiza é a lib. A sessão fica em `whatsapp-bot/auth`, independente da pasta de onde o `node` é chamado. Ao cair, registra o código e reconecta com espera crescente (3 s até 60 s); em 401, 403, 411 e 440 não reconecta. Lê o `.env` da raiz (o mesmo da API) para pegar a `API_KEY` que envia ao `/agente`.

### 6.5 Acesso às rotas — `app/routes/`

O OAuth exige URL pública (ngrok em dev), e o túnel expõe a API inteira. Por isso nenhuma rota que lê ou grava dado responde sem credencial:

| Rota | Quem chama | Proteção |
| --- | --- | --- |
| `POST /agente` | bot | `Authorization: Bearer <API_KEY>`, conferida em `exigir_chave`. Chave errada ou ausente: 401. `API_KEY` vazia no `.env`: 503, a rota nunca fica aberta. |
| `GET /autorizar`, `GET /oauth2callback` | navegador do cuidador e Google | convite assinado com `OAUTH_SEGREDO`, de uso único (ver [`GOOGLE-CALENDAR.md`](GOOGLE-CALENDAR.md)). Header não serve aqui: quem chama é um navegador. |
| `/docs`, `/redoc`, `/openapi.json` | — | desligadas; `EXPOR_DOCS=1` religa, só em dev |
| `GET /saude` | qualquer um | aberta: só devolve `{"status":"ok"}` |

A `API_KEY` é uma chave única, compartilhada entre o bot e a API. Trocar a chave exige reiniciar os dois.

---

## 7. Memória

- **Checkpointer:** `PostgresSaver` no mesmo banco da agenda quando há `DATABASE_URL` de Postgres; sem ela, `SqliteSaver` em `dados/conversas.sqlite` (`app/memory/conversas.py`). Um thread por grupo (`thread_id` = JID). No Postgres, um pool de conexões com `prepare_threshold=0` (o pooler do Neon não aceita prepared statements) e conexão testada antes do uso (o Neon derruba conexão ociosa); as tabelas `checkpoints*` são criadas na primeira mensagem.
- **Histórico:** últimas 12 falas, mensagens e respostas do assistente (`app/memory/historico.py`). É o que permite entender "ela", "essa consulta" e "sim, foi". O Roteador vê só as 4 últimas.
- **Um compromisso em aberto por cuidador** (`abertos`). O esquecido sai sozinho em `limpar` (`vigentes`): data que já passou ou 2 horas sem mensagem. Na pergunta de remarcação, "sim" aplica o dado novo ao compromisso; "não, é outro" troca o compromisso em aberto pelo novo, e nessa rodada a LLM só redige a resposta, sem a tool de gravar.
- **Gravou e não sobrou nenhum em aberto** → o thread inteiro é apagado: a conversa some, o compromisso fica no banco.
- **Texto cru não fica salvo:** `limpar` zera a mensagem; rascunhos da LLM nunca entram no estado.
- **`RETER_HISTORICO=1`** desliga a limpeza para inspecionar o grafo. **Só em desenvolvimento, com dados fictícios.**

**Armadilha verificada:** o `SqliteSaver` **não implementa** `prune()`, `delete_for_runs()` nem `copy_thread()` — levantam `NotImplementedError`. O único método de limpeza que funciona é `delete_thread(thread_id)`.

---

## 8. Estrutura de pastas

```text
app/
├── main.py              # FastAPI; monta o índice do Guia ao subir
├── routes/              # ENTRADA: todos os endpoints HTTP
│   ├── agente.py        #   POST /agente (exige API_KEY), GET /saude
│   └── oauth.py         #   /autorizar, /oauth2callback (convite assinado)
├── agents/              # os 3 agentes
│   ├── roteador.py
│   ├── secretario.py
│   └── especialista.py
├── graph/               # orquestração
│   ├── estado.py
│   └── grafo.py
├── tools/               # só tools que os agentes chamam
│   ├── agenda.py
│   ├── consultar_agenda.py
│   └── pega_contexto.py
├── memory/
│   ├── conversas.py     #   checkpointer
│   └── historico.py     #   últimas 12 falas
├── rag/RAG.py           # índice do Guia
├── integrations/        # SAÍDA: chamadas a APIs externas
│   └── calendario.py    #   Google Calendar
├── database/
│   ├── banco.py         #   conexao e schema
│   ├── grupos.py
│   ├── cuidadores.py
│   ├── idosos.py
│   ├── compromissos.py
│   └── tokens.py
├── schemas/
│   ├── compromisso.py   #   modelo Pydantic, formatos, datas
│   └── mensagem.py      #   corpo e resposta do POST /agente
├── config/
│   ├── configuracoes.py #   .env, caminhos, limites
│   └── modelo_llm.py    #   obter_llm(): o mesmo cliente Groq para todos
└── rede-neural/         # LSTM de detecção de queda (à parte do grafo)
```

**Dependências só descem:** `routes → graph → agents → tools → database / integrations / rag`. Nenhum agente chama outro; o Especialista importa do Secretário só a função `validar_resposta` e o texto `IDOSOS_DO_GRUPO` (para cada regra existir em um lugar só).

---

## 9. Como rodar

Todos os comandos **da raiz do projeto**. No PowerShell troque `/` por `\` (no Bash, `\` é escape e o comando falha).

**API:**

```bash
./.venv/Scripts/python.exe -m uvicorn app.main:app --reload --port 8000
```

Espere o índice do Guia (`[RAG] índice carregado`, ou `[RAG] ... trechos indexados` na primeira vez) e confirme com `curl http://localhost:8000/saude`. Para ver o conteúdo no log (só com dados fictícios): `DEBUG_AGENTES=1` antes do comando. O `.env` precisa da `API_KEY` (§6.5); para abrir o `/docs` em dev, `EXPOR_DOCS=1`.

**Bot:**

```bash
cd whatsapp-bot && node bot.js
```

Na primeira vez, leia o QR code com o WhatsApp do celular (Aparelhos conectados). A sessão fica em `whatsapp-bot/auth/`.

**Sem WhatsApp:**

```bash
curl -s localhost:8000/agente -H "Content-Type: application/json" \
  -H "Authorization: Bearer $API_KEY" \
  -d '{"mensagem": "a vo tem consulta no cardiologista quinta as 15h", "grupo": "teste-1", "autor": "Responsavel A"}'
```

`tests/` e `scripts/` não são versionados: ficam só na máquina de quem desenvolve.

**Testes** (LLM, Guia e Google falsos; banco temporário):

```bash
./.venv/Scripts/python.exe -m pytest
```

**Avaliação do Roteador** (LLM real, 32 mensagens rotuladas em `scripts/mensagens_roteador.csv`):

```bash
./.venv/Scripts/python.exe scripts/avaliar_roteador.py
```

**Banco:**

```bash
sqlite3 -header -column dados/agenda.sqlite "SELECT c.id, c.tipo, c.especialidade, i.nome AS idoso, c.data, c.horario, cu.nome AS responsavel, c.status FROM compromissos c JOIN idosos i ON i.id = c.idoso_id LEFT JOIN cuidadores cu ON cu.id = c.responsavel_id ORDER BY c.id;"
```

---

## 10. Quando o bot parece não reagir

Rode com `DEBUG_BOT=1 node bot.js`: o terminal mostra cada evento recebido (só metadados) e o estado da conexão.

| Sintoma | Causa | O que fazer |
| --- | --- | --- |
| `Reconectando...` em loop, `Codigo: 405` | versão do WhatsApp Web recusada: Baileys desatualizado | atualizar o `@whiskeysockets/baileys` |
| `Codigo: 440` e o bot encerra | outra instância do bot na mesma sessão | manter só uma ligada |
| `Codigo: 401` e o bot encerra | o WhatsApp removeu o aparelho | apagar `whatsapp-bot/auth` e ler o QR de novo |
| Nenhum `[debug] upsert` ao mandar mensagem | o WhatsApp não entrega ao aparelho do bot | parear de novo: desconectar o aparelho no celular, apagar `whatsapp-bot/auth/`, ler o QR |
| `upsert` com `tem texto: false` | mensagem não descriptografada | parear de novo (mesmo passo acima) |
| Sua própria mensagem chega como `type: append` | nesta versão do WhatsApp, o que o seu número envia pelo celular não chega como `notify` | testar com **outra pessoa** do grupo; o modo `RESPONDER_PROPRIAS=1` não cobre esse caso |
| Grupo recebe "Nao consegui analisar a mensagem agora" e o terminal do bot mostra `API respondeu 401` ou `503` | `API_KEY` diferente entre bot e API (401) ou ausente no `.env` (503) | conferir a `API_KEY` no `.env` da raiz e reiniciar a API e o bot |
| Erro `processing offline notification` logo ao conectar | o Baileys falha ao ler eventos de grupo acumulados | inofensivo: o bot segue funcionando |

O bot só processa mensagens de **grupo** (`@g.us`) que comecem com `!cuidador`. Outros comandos com `!` são ignorados.

---

## 11. O que ainda não existe

- **Mais de um compromisso em aberto do mesmo cuidador.** Cada cuidador tem um; se ele anuncia outro antes de gravar o primeiro, "não, é outro exame" fica com o novo e descarta o antigo, que nunca foi gravado.
- **Expurgo do histórico abandonado.** O compromisso esquecido sai de `abertos` em 2 horas, mas o histórico de um grupo que nunca grava fica guardado; o `SqliteSaver` não lista threads por data (no Postgres daria por SQL, ainda não feito).
- **Apagar os próprios dados pelo grupo.** Hoje só à mão, no banco.
- **Link de autorização vai no grupo.** O convite é assinado com `OAUTH_SEGREDO` (não dá para trocar o cuidador na URL), mas é enviado no grupo: outro membro que clicar antes autoriza a própria agenda no lugar do cuidador. Enviar no privado resolve. O uso único (§6.5) só fecha o link depois que alguém conecta.
- **Chave por usuário.** A `API_KEY` é uma só, do bot. Não há login nem permissão por pessoa na API.
- **LID × telefone.** Se o WhatsApp mandar o mesmo participante ora por LID, ora por telefone, ele vira dois cuidadores. O bot prefere sempre o LID.
- **Tempo de transporte** (C4: Secretário): sem API de mapas, a LLM teria que chutar.
- **Rede neural no fluxo de mensagens.** O LSTM de detecção de queda (`app/rede-neural/`) não está ligado ao grafo nem ao diagrama C4.
- **Contêiner da API.** O `compose.yml` sobe só o Postgres; a API e o bot rodam fora dele.
- **Sair da `langchain-community`.** Usada só pelo `PyPDFLoader`, e sendo descontinuada.

Decisões pendentes estão em [`PLANO-REFATORACAO.md`](PLANO-REFATORACAO.md) §13.

---

## 12. Dependências externas

- **LLM:** `openai/gpt-oss-20b` no Groq, pelo `langchain-groq`. Chave `GROQ_API_KEY` no `.env`; modelo trocável por `GROQ_MODEL`. Configuração em `app/config/modelo_llm.py`:
  - `max_tokens=2000`: o modelo raciocina antes de responder; com limite curto, a resposta chega vazia;
  - `reasoning_format="hidden"`: sem isso o raciocínio vaza no conteúdo;
  - `reasoning_effort="low"`: o raciocínio é a maior parte dos tokens gastos; `GROQ_REASONING_EFFORT=medium` no `.env` volta ao padrão do Groq.
- **Embeddings:** `intfloat/multilingual-e5-base`, via `sentence-transformers`, local. ~1 GB entre modelo e `torch`.
- **Banco:** SQLite (padrão) ou PostgreSQL 16 (Neon ou `compose.yml`), por `psycopg[binary,pool]`; memória da conversa por `langgraph-checkpoint-postgres`.
- **Google:** `google-auth`, `google-auth-oauthlib`, `google-api-python-client`.
- **LangGraph 1.2.20**, **FastAPI/uvicorn**, **Baileys 7.2.1**, **pytest**.

---

## 13. Documentação do LangGraph

| Página | O que cobre |
| --- | --- |
| [Graph API — control flow](https://docs.langchain.com/oss/python/langgraph/graph-api-control-flow) | sequências, ramificações e arestas condicionais — a base de `grafo.py` |
| [`StateGraph.add_conditional_edges`](https://reference.langchain.com/python/langgraph/graph/state/StateGraph/add_conditional_edges) | assinatura do método que faz o roteamento |
| [Persistence](https://docs.langchain.com/oss/python/langgraph/persistence) | checkpointer, `thread_id` e retomada de conversa |
| [Checkpointers](https://docs.langchain.com/oss/python/integrations/checkpointers) | backends disponíveis — memória, SQLite, Postgres, Mongo, Redis |

---

## 14. Histórico

1. **CrewAI 1.15.28** — dois agentes em sequência, guardrails como parâmetro de framework.
2. **LangGraph 1.2.20** (10/11/2026) — três agentes (Intérprete, Coordenador, Guia) escolhidos por comandos (`!agenda`, `!compromisso`, `!andamento`, `!duvida`); cada etapa de cada agente era um nó do grafo.
3. **Refatoração para o C4** (30/11/2026) — comando único `!cuidador`, Roteador por LLM, Secretário (Intérprete + Coordenador) e Especialista (Guia + perguntas sobre a agenda); um nó por agente; pastas por responsabilidade; Google Calendar com edição e cancelamento; preparos depois de gravar. Passo a passo em [`PLANO-REFATORACAO.md`](PLANO-REFATORACAO.md).
4. **Autenticação das rotas** (11/12/2026) — `API_KEY` por Bearer no `/agente`, documentação automática desligada, convite OAuth de uso único e token revogado tratado como ausente (§6.5).
5. **Memória no Postgres** (14/12/2026) — com `DATABASE_URL`, o checkpointer vai para o mesmo banco da agenda (`PostgresSaver`); sem ela, segue SQLite local (§7).
