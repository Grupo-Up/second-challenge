# CONTEXT.md — estado atual do projeto

Retrato de onde o projeto está, para quem chega agora (pessoa ou IA) entender o contexto sem ler tudo. Atualizado em **08/12/2026**.

- Visão do produto e decisões: [`CLAUDE.md`](CLAUDE.md)
- Regras para agentes de código: [`AGENTS.md`](AGENTS.md)
- Funcionamento interno: [`docs/ARQUITETURA.md`](docs/ARQUITETURA.md) · agentes e tools: [`docs/AGENTES-E-TOOLS.md`](docs/AGENTES-E-TOOLS.md)

---

## 1. Em uma frase

Assistente num grupo familiar de WhatsApp que transforma combinações sobre os cuidados de uma pessoa idosa ("a vó tem cardiologista quinta às 15h", "eu levo ela") em compromissos na agenda de quem aceitou acompanhar, e responde dúvidas de cuidado a partir do Guia do Cuidador. Projeto acadêmico; MVP com dados fictícios.

## 2. Onde estamos

| Item | Situação |
| --- | --- |
| Branch | `refactor/refatoracao-da-arquitetura` |
| Refatoração para o C4 | Executada (30/11/2026), etapas 1 a 9 do [`PLANO-REFATORACAO.md`](docs/PLANO-REFATORACAO.md) |
| Banco conforme o diagrama | Executado (01/12/2026): tabelas `grupos`, `cuidadores`, `idosos`; tudo filtrado por grupo |
| Testes | 237 passando (`pytest`, LLM/Google/Guia falsos, banco temporário) |
| Git | **Nada disso está commitado.** Arquivos movidos, novos e removidos ainda no working tree |
| `tests/`, `scripts/`, `pytest.ini` | **Não versionados** (decisão de 08/12/2026): ficam só na máquina de quem desenvolve |

## 3. Como funciona hoje

```text
!cuidador <texto> ──► bot.js ──POST /agente──► Roteador ──┬──► Secretário ──► (preparos, 1x) ──┐
                                                          ├──► Especialista ──────────────────┼──► limpar ──► resposta
                                                          └──► esclarecer (texto fixo) ───────┘
```

| Agente | Faz | Tools | Escreve? |
| --- | --- | --- | --- |
| Roteador | Escolhe `secretario`, `especialista` ou `esclarecer` (enum validado em código) | — | não |
| Secretário | Registra, completa, altera e cancela compromissos | `agenda`, `consultar_agenda` | **único** |
| Especialista | Dúvidas de cuidado (Guia, com página) e perguntas sobre a agenda; preparos após gravar | `pega_contexto`, `consultar_agenda` | não |

- **Stack:** Python 3.12, FastAPI, LangGraph 1.2.20, Groq (`openai/gpt-oss-20b`), embeddings locais `intfloat/multilingual-e5-base`, SQLite (padrão) ou PostgreSQL, Google Calendar (OAuth por cuidador), bot Node com Baileys.
- **Memória:** checkpointer SQLite, um thread por grupo, últimas 12 falas; thread apagado quando o compromisso é gravado.
- **Regra de ouro:** a LLM decide e redige; código decide se pode. Gravar exige campos obrigatórios + responsável confirmado (só quem escreveu "eu levo"). Resposta só diz que gravou se a tool confirmou.

## 4. Requisitos acadêmicos (CLAUDE.md §9)

| Requisito | Situação | Onde |
| --- | --- | --- |
| ≥ 2 agentes colaborando | Atendido: 3 agentes, colaboração pelo estado do grafo + preparos Secretário → Especialista | `app/agents/`, `app/graph/` |
| Rede neural simples | **Parcial:** LSTM de detecção de queda (sensores de acelerômetro/giroscópio) treinado, mas fora do fluxo de mensagens e fora do C4. Papel final ainda não definido pela equipe | `app/rede-neural/` |
| Base de conhecimento | Atendido: Guia do Cuidador (PDF, 250 p.) indexado localmente | `app/rag/`, `arquivos/` |
| MLOps e experimentação | **Parcial:** script de avaliação do Roteador (32 mensagens rotuladas, acurácia e matriz de confusão), ainda não rodado com a LLM real; rede neural com EDA e scripts de teste. Avaliação do Secretário e do Especialista, com rastreamento no MLflow, fica para a próxima branch | `scripts/`, `app/rede-neural/` |
| Agentes com acesso a API | Atendido: Google Calendar e Groq | `app/integrations/`, `app/config/` |
| Versionamento | Git/GitHub com PRs; refatoração pendente de commit | — |
| Ética e explicabilidade | **Parcial:** guardrails determinísticos, `rota` na resposta, logs só com metadados, minimização entre agentes. Faltam aviso/consentimento aos participantes e exclusão de dados pelo grupo | `app/agents/`, `README.md` §Privacidade |
| Recurso publicado nos últimos 2 anos | **Não registrado.** Candidatos (a confirmar pela equipe): `gpt-oss-20b` (2025), LangGraph 1.x (2025) | — |
| MVP funcional | Atendido: demonstrável por WhatsApp ou `curl` com perfis fictícios | `README.md` §Como rodar |

## 5. Pendências

**Para fechar a branch**

- Commitar a refatoração e abrir PR para `main`.
- Registrar no `CLAUDE.md`, com aprovação da equipe: o banco já suporta **vários idosos por grupo** (hoje listado como "ainda não definido"), e o compromisso em aberto passou a ser **um por cuidador** (o §10 ainda diz "um aberto por grupo").
- Os cuidadores que já tinham conectado o Google precisam autorizar de novo, pelo link de convite novo.

**Bugs conhecidos**

- Emergência sem resposta: o Guia não cita SAMU nem pronto-socorro, e "Não sei" passa no guardrail. Para "falta de ar" ou "boca torta", o Especialista pode responder só "Não sei". Correção proposta (resposta fixa em código antes do Roteador) **aguarda decisão do grupo**.
- Modo `RESPONDER_PROPRIAS=1` do bot não funciona: mensagens do próprio número chegam como `append`.

**Em aberto no produto**

- Local obrigatório para gravar, ou só perguntado sem travar.
- Link de autorização do Google é enviado no grupo (deveria ir no privado).
- Um só compromisso em aberto por cuidador.
- Sem comando para a família apagar os próprios dados.
- Papel da rede neural no fluxo e no C4.
- Tempo de transporte, contêineres, `PostgresSaver`, migração para WhatsApp Business API.
- Diagrama C4: Google Agenda duplicado, lugar da rede neural.

**Ainda não decidido pela equipe** (não tratar como decisão): canal definitivo de mensagens, provedor de calendário definitivo, modelo de linguagem e infraestrutura, papel da rede neural, áudio. Lista completa em `CLAUDE.md` §10.

## 6. Comandos

Da raiz, com o Python do `.venv` (o do sistema não tem as dependências):

```bash
./.venv/Scripts/python.exe -m pytest -q                                  # testes
./.venv/Scripts/python.exe -m uvicorn app.main:app --reload --port 8000  # API
./.venv/Scripts/python.exe scripts/avaliar_roteador.py                   # avaliação do Roteador (LLM real, gasta cota)
cd whatsapp-bot && node bot.js                                           # bot
```

## 7. Mapa dos documentos

| Arquivo | Para quê |
| --- | --- |
| `CLAUDE.md` | Visão, princípios, decisões tomadas e pendentes |
| `AGENTS.md` | Regras e convenções para quem altera o código |
| `CONTEXT.md` | Este retrato do estado atual |
| `README.md` | Instalação, como rodar, privacidade, status |
| `docs/ARQUITETURA.md` | Grafo, agentes, tools, banco, memória, solução de problemas |
| `docs/AGENTES-E-TOOLS.md` | Referência rápida de agentes e tools |
| `docs/PLANO-REFATORACAO.md` | Plano da refatoração para o C4, execução e desvios |
| `docs/GOOGLE-CALENDAR.md` | OAuth e integração com o Google |
| `docs/banco.dbml` | Modelo do banco (dbdiagram.io) |
