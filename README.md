# Agentes de IA para apoio aos cuidados de idosos

Três agentes de IA que acompanham, num grupo familiar de WhatsApp, as combinações sobre os cuidados de uma pessoa idosa: transformam o que foi dito em compromissos organizados — consulta, exame, retorno —, perguntam o que falta, gravam na agenda (e no Google Calendar) de quem aceitou acompanhar, e respondem dúvidas de cuidado a partir do Guia do Cuidador.

O objetivo é reduzir esquecimentos e evitar que informações importantes se percam no meio das mensagens, sem substituir a confirmação humana nem a autonomia da pessoa idosa.

Projeto acadêmico. Visão do produto em [`CLAUDE.md`](CLAUDE.md); funcionamento interno em [`docs/ARQUITETURA.md`](docs/ARQUITETURA.md).

---

## Como funciona

Tudo passa por um comando só:

```text
!cuidador a vo tem consulta no cardiologista quinta as 15h, na clinica do centro
!cuidador eu levo ela
!cuidador quando e a consulta?
!cuidador como prevenir quedas em casa?
```

Mensagem sem `!cuidador` não é processada — conversa comum nem chega à API.

```text
bot.js ──► API ──► Roteador ──┬──► Secretário ──► (preparos) ──┐
                              ├──► Especialista ───────────────┼──► resposta no grupo
                              └──► esclarecer ─────────────────┘
```

**Roteador.** Lê a mensagem e decide quem atende. Não responde ao grupo e não grava nada.

**Secretário.** Registra o compromisso ao longo da conversa: "a vó tem consulta quinta às 15h", depois "é na clínica do centro", depois "eu levo ela" — tudo vira um compromisso só. Pergunta o que falta e só grava quando há os dados obrigatórios **e alguém aceitou acompanhar**: o sistema não escolhe quem leva a pessoa idosa. Se uma mensagem contradiz o combinado, nada é sobrescrito: ele pergunta se é remarcação. Também altera e cancela compromissos já gravados.

**Especialista.** Responde perguntas — sobre o cuidado da pessoa idosa, a partir do Guia do Cuidador e citando a página, ou sobre a agenda dela. Se o Guia não cobre a pergunta, diz que não sabe; nunca indica medicamento ou dose.

**Preparos.** Quando um compromisso novo é gravado, o Especialista procura no Guia algum preparo para aquele tipo de compromisso e, se achar, acrescenta à confirmação.

**Guardrails.** Código Python determinístico, não IA, verifica cada passo: dado obrigatório presente, data válida e futura, data que cai no dia da semana citado na mensagem, responsável confirmado, duplicata, conflito de horário no Google Calendar; e reprova resposta que afirme ter gravado, alterado ou cancelado sem a ferramenta confirmar, que invente data ou horário, ou que oriente medicação.

---

## Instalação

**Pré-requisitos:** Python 3.12, Node.js 22+, uma chave de API do [Groq](https://console.groq.com).

```bash
# 1. Ambiente Python
python -m venv .venv
./.venv/Scripts/python.exe -m pip install -r requirements.txt

# 2. Dependências do bot
cd whatsapp-bot && npm install && cd ..
```

Crie um `.env` na raiz (não vai para o repositório):

```ini
GROQ_API_KEY=sua_chave_aqui
# Google Calendar: URL publica (ngrok em dev) + /oauth2callback
OAUTH_REDIRECT_URI=https://seu-tunel.ngrok-free.app/oauth2callback
# Assina o link de autorizacao. Gere com:
# python -c "import secrets; print(secrets.token_urlsafe(32))"
OAUTH_SEGREDO=uma_chave_aleatoria
# Chave que o bot envia para a API (Authorization: Bearer). Sem ela o
# /agente recusa tudo. Gere com o mesmo comando acima.
API_KEY=outra_chave_aleatoria
# Opcional, em dev: liga /docs, /redoc e /openapi.json
# EXPOR_DOCS=1
# Opcional, em dev: sobe sem montar o indice do Guia (montado na primeira busca)
# PULAR_GUIA=1
```

**O download é grande:** o índice do Guia roda o modelo de embeddings na própria máquina (`torch` + `sentence-transformers`, cerca de 1 GB). A linha `--extra-index-url` no `requirements.txt` evita a versão com CUDA, de vários GB.

**Google Calendar:** precisa do `credentials_web.json` (OAuth client "Web application" do Google Cloud) na raiz. Passo a passo em [`docs/GOOGLE-CALENDAR.md`](docs/GOOGLE-CALENDAR.md).

### O link de autorização da agenda

Cada cuidador conecta a própria agenda do Google. O link chega pelo grupo na primeira vez que um compromisso dele é gravado:

1. O Secretário grava um compromisso. Se o responsável ainda não tem token, a tool grava só no banco e devolve `AVISO: Google Calendar NAO foi atualizado` com o link `/autorizar?convite=...`.
2. O bot repassa o aviso e o link ao grupo.
3. O cuidador abre o link. `/autorizar` confere o convite (assinado com `OAUTH_SEGREDO`, vale 7 dias, uso único) e redireciona (302) para a tela de consentimento do Google.
4. Depois que ele aceita, o Google chama `/oauth2callback`, que confere o convite de novo, troca o `code` pelo token e grava em `tokens_calendar`, usando o `cuidador_id` como chave.
5. No mesmo callback, `sincronizar_pendentes` cria no Calendar os compromissos que estavam só no banco. Os que conflitam com a agenda são cancelados. A página "agenda conectada" mostra os totais.

Convite alterado, vencido ou de agenda já conectada volta **400**. Se a pessoa revogar o acesso no Google, o token é apagado e o próximo compromisso manda um link novo.

```mermaid
sequenceDiagram
    actor G as Grupo
    participant B as Bot WhatsApp
    participant A as API (Secretário)
    participant DB as Banco
    actor C as Cuidador
    participant GO as Google

    G->>B: !cuidador mensagem com o compromisso
    B->>A: POST /agente
    A->>DB: busca token do cuidador (checagem de conflito)
    DB-->>A: sem token
    A->>DB: grava compromisso só no banco
    A-->>B: AVISO Calendar nao atualizado + link /autorizar?convite=...
    B-->>G: aviso e link

    C->>A: GET /autorizar?convite=...
    A->>A: confere assinatura, validade e uso único
    A-->>C: 302 para o consentimento
    C->>GO: autoriza o acesso à agenda
    GO-->>C: redirect com code e state
    C->>A: GET /oauth2callback?code=...&state=convite
    A->>A: confere o convite de novo
    A->>GO: troca code por token
    GO-->>A: access_token e refresh_token
    A->>DB: salva token (cuidador_id)
    A->>DB: busca pendentes sem evento_calendar
    A->>GO: cria eventos sem conflito
    A->>DB: grava evento_calendar e cancela os com conflito
    A-->>C: página "agenda conectada" com os totais
```

### O banco da agenda

Por padrão **não precisa instalar nada**: os compromissos vão para `dados/agenda.sqlite` e a memória da conversa para `dados/conversas.sqlite`, criados na primeira mensagem. Com `DATABASE_URL` de PostgreSQL (Neon ou o `compose.yml`), agenda, Guia e memória da conversa vão todos para o banco. O `psycopg[binary,pool]` já vem no `requirements.txt`. Para o Postgres local:

```bash
docker compose up -d
```

e no `.env`: `DATABASE_URL=postgresql://agenda_app:agenda_dev_password@localhost:5432/agenda`.

---

## Como rodar

Dois processos, em dois terminais, **da raiz do projeto**. No PowerShell troque `/` por `\`.

**Terminal 1 — API:**

```bash
./.venv/Scripts/python.exe -m uvicorn app.main:app --reload --port 8000
```

Na primeira vez, a API monta o índice do Guia antes de atender (alguns minutos) e o salva em `dados/`; nas seguintes, só carrega. Confirme com `curl http://localhost:8000/saude` → `{"status":"ok"}`.

**Terminal 2 — bot:**

```bash
cd whatsapp-bot
node bot.js
```

Na primeira execução, leia o QR code com o WhatsApp do celular (Aparelhos conectados). Depois, num grupo: `!cuidador` sem texto mostra exemplos de uso.

**Sem WhatsApp:**

```bash
curl -s localhost:8000/agente -H "Content-Type: application/json" \
  -H "Authorization: Bearer $API_KEY" \
  -d '{"mensagem": "a vo tem consulta no cardiologista quinta as 15h", "grupo": "teste-1", "autor": "Responsavel A"}'
```

A resposta traz `rota` (quem atendeu), `compromisso` e `faltantes`.

**Testes:**

```bash
./.venv/Scripts/python.exe -m pytest
```

Rodam sem LLM, sem Google e sem o banco real.

**Avaliação do Roteador** (usa a LLM real):

```bash
./.venv/Scripts/python.exe scripts/avaliar_roteador.py
```

Bot que não reage, erro 405 e outros problemas: [`docs/ARQUITETURA.md`](docs/ARQUITETURA.md) §10.

---

## Os arquivos

```text
challenge-2/
├── app/
│   ├── main.py            # sobe o FastAPI
│   ├── routes/            # endpoints: /agente, /saude, OAuth do Google
│   ├── agents/            # Roteador, Secretário, Especialista
│   ├── graph/             # o grafo LangGraph e o estado
│   ├── tools/             # agenda, consultar_agenda, pega_contexto
│   ├── memory/            # checkpointer e histórico do grupo
│   ├── rag/               # índice do Guia do Cuidador
│   ├── integrations/      # Google Calendar
│   ├── database/          # SQLite/PostgreSQL, compromissos, tokens
│   ├── schemas/           # modelo do compromisso, corpo da API
│   ├── config/            # .env, caminhos, cliente da LLM
│   └── rede-neural/       # LSTM de detecção de queda
├── tests/                 # pytest (local, não versionado)
├── scripts/               # avaliação do Roteador (local, não versionado)
├── whatsapp-bot/bot.js    # bot do WhatsApp (Baileys)
├── arquivos/              # PDF do Guia do Cuidador
├── dados/                 # fora do repositório: agenda e conversas
├── docs/                  # arquitetura, Google Calendar, plano de refatoração
├── compose.yml            # PostgreSQL, alternativa ao SQLite
├── CLAUDE.md
└── README.md
```

Descrição de cada módulo em [`docs/ARQUITETURA.md`](docs/ARQUITETURA.md) §8.

### Não versionado

| Caminho | Por quê |
| --- | --- |
| `.env` | chave do Groq e configuração local |
| `credentials_web.json` | segredo do OAuth client do Google |
| `whatsapp-bot/auth/` | sessão do WhatsApp pareada: quem tiver esses arquivos acessa a conta |
| `dados/` | compromissos e conversas, em SQLite: contém informação de saúde |
| `.venv/`, `whatsapp-bot/node_modules/` | dependências, reinstaláveis |
| `tests/`, `scripts/`, `pytest.ini` | testes e avaliação ficam só na máquina de quem desenvolve |

---

## Stack

| Camada | Tecnologia |
| --- | --- |
| Orquestração de agentes | LangGraph 1.2.20 + langchain-groq |
| Modelo | `gpt-oss-20b` no Groq |
| Base de conhecimento | `multilingual-e5-base` + `sentence-transformers`, local |
| Agenda | SQLite (padrão) ou PostgreSQL 16; Google Calendar por responsável |
| API | FastAPI + uvicorn |
| WhatsApp | Baileys 7.2.1 (Node) |
| Validação | Pydantic + regex |
| Testes | pytest |

---

## Privacidade

As conversas podem conter informações de saúde. LGPD e minimização de dados são requisito desde o início.

- **O texto das mensagens não fica gravado.** O estado guarda o compromisso estruturado e as últimas 12 falas; quando o compromisso é gravado, a conversa daquele grupo é apagada. `RETER_HISTORICO=1` desliga isso — **só em desenvolvimento, com dados fictícios**.
- **O compromisso gravado fica** no banco local (`dados/`, fora do repositório) e no Google Calendar do responsável que autorizou.
- **Os logs só têm metadados:** rota, campos faltantes, se gravou, se houve preparo. `DEBUG_AGENTES=1` liga o conteúdo — **só com dados fictícios**.
- **Minimização entre agentes:** o Roteador não vê o compromisso; a busca de preparos leva só tipo e especialidade.
- **O índice do Guia é local:** nenhuma pergunta sai da máquina para ser indexada. A mensagem em si vai ao Groq, como em todo o fluxo.
- **O bot só processa mensagens de grupo** que comecem com `!cuidador`.
- **Ainda não há** comando para a família apagar os próprios dados; hoje só à mão.
- **Não ligue o LangSmith** (`LANGSMITH_TRACING=true`) com dados reais: ele envia o conteúdo para um serviço externo.

---

## Status

Protótipo funcional, demonstrável com perfis fictícios.

**Funciona:** roteamento por LLM, registro do compromisso ao longo da conversa (um em aberto por cuidador), pergunta do que falta, detecção de contradição e remarcação, gravação no banco e no Google Calendar do responsável que aceitou acompanhar, alteração e cancelamento refletidos no Google, perguntas sobre a agenda, dúvidas de cuidado pelo Guia com página citada, preparos após gravar, e avaliação do Roteador com mensagens rotuladas.

**Ainda não existe:** mais de um compromisso em aberto do mesmo cuidador, comando para apagar dados, identidade forte do responsável, tempo de transporte, rede neural ligada ao fluxo de mensagens, contêineres. Lista completa em [`docs/ARQUITETURA.md`](docs/ARQUITETURA.md) §11.
