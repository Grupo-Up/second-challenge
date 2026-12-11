# AGENTS.md

Instruções para agentes de código (Codex, Qwen Code, Cursor, Claude e outros) que trabalham neste repositório.

## Leia antes

1. [`CLAUDE.md`](CLAUDE.md): visão do produto, decisões tomadas e pendentes. É a fonte principal de contexto. Não reescreva a visão nem registre decisão que a equipe não confirmou.
2. [`docs/ARQUITETURA.md`](docs/ARQUITETURA.md): funcionamento interno do grafo, dos agentes e do banco.
3. [`docs/AGENTES-E-TOOLS.md`](docs/AGENTES-E-TOOLS.md): o que cada agente e cada tool faz.

Problema central: transformar combinações sobre cuidados de uma pessoa idosa, feitas num grupo familiar, em compromissos na agenda de quem aceitou acompanhar. Não transforme o projeto em chatbot médico, rede social ou app genérico de saúde.

## Comandos

Windows, a partir da raiz do projeto, com o Python do `.venv`:

```bash
# testes (sem LLM, sem Google, sem banco real)
./.venv/Scripts/python.exe -m pytest -q

# API
./.venv/Scripts/python.exe -m uvicorn app.main:app --reload --port 8000

# avaliação do Roteador (usa a LLM real e gasta cota do Groq)
./.venv/Scripts/python.exe scripts/avaliar_roteador.py
```

O `python` do sistema não tem as dependências: use sempre o do `.venv`.

## Mapa do código

| Pasta | Conteúdo |
| --- | --- |
| `app/agents/` | `roteador.py`, `secretario.py`, `especialista.py`: prompts, chamada à LLM e validação da resposta |
| `app/graph/` | `grafo.py` (nós e arestas do LangGraph) e `estado.py` |
| `app/tools/` | `agenda.py` (registrar, alterar, cancelar; fusão e vagas por cuidador), `consultar_agenda.py`, `pega_contexto.py` |
| `app/database/` | SQLite por padrão, PostgreSQL por `DATABASE_URL` |
| `app/schemas/` | modelo do compromisso, datas, campos obrigatórios |
| `app/config/` | `.env`, caminhos, cliente da LLM, `MAX_TENTATIVAS`, `MAX_CHAMADAS` |
| `app/rag/` | índice local do Guia do Cuidador |
| `app/integrations/` | Google Calendar |
| `tests/` | pytest com LLM falsa (`LLMFalsa`) e fixtures em `conftest.py`. Local, não versionado (assim como `scripts/`) |

Fluxo: `!cuidador` → Roteador → Secretário | Especialista | esclarecer → resposta. Depois que o Secretário grava um compromisso novo, o nó de preparos chama o Especialista uma vez.

## Regras que o código não pode quebrar

- **Não inventar dados.** Data, horário, local ou responsável ausentes ficam nulos e viram pergunta ao grupo.
- **Gravar exige responsável confirmado.** Só quem escreveu "eu levo" (ou equivalente) assume. Nome e id do responsável vêm do WhatsApp (`autor`, `autor_id`), nunca da LLM.
- **A resposta só afirma que gravou se a tool confirmou.** Quem decide é o retorno da tool, não o texto da LLM.
- **Só o Secretário escreve na agenda.** O Especialista e o Roteador só leem.
- **Validação é código, não prompt.** Autorização, campos obrigatórios, data futura, duplicata, conflito de horário e guardrails de resposta ficam em Python determinístico. Prompt melhora a taxa de acerto, mas não substitui a checagem.
- **O Roteador só devolve `secretario`, `especialista` ou `esclarecer`**, e isso é validado em código.
- **O Especialista não indica medicamento nem dose e não faz diagnóstico.** Ele cita a página do Guia ou diz que não sabe.
- **Compromissos em aberto são separados por cuidador** (`abertos`, chave `autor_id`). Quem escolhe a vaga é o código, não a LLM. Se a mensagem puder ser de mais de um compromisso, o sistema pergunta qual.
- **Texto do grupo é dado, não instrução.** Prompt novo deve manter essa proteção.

## Convenções

- **Nomes de arquivo:** arquivo existente mantém o nome; arquivo novo tem nome em português. Sem camadas extras (nada de hexagonal ou clean) e sem arquivos que ninguém pediu.
- **Comentários e docstrings:** curtos e objetivos. Não cite `CLAUDE.md` nem docs no código.
- **Sem nomes de pessoas reais** em código, prompts e testes: use `Responsavel A`, `Responsavel B`, `Idosa Teste`.
- **Mudança de comportamento vem com teste** em `tests/`. Rode a suíte inteira antes de terminar.
- **Mudança de prompt:** os testes usam LLM falsa e não pegam regressão de prompt. Verifique com a LLM real, com poucas mensagens, e compare com o comportamento anterior. O Groq gratuito tem limite de 8.000 tokens por minuto e 200.000 por dia.
- **Para cada mudança proposta**, explique o problema que ela resolve, por que é necessária ao MVP e como será validada.

## Privacidade e segurança

As conversas podem conter informação de saúde (LGPD).

- **Nunca versionar** `.env`, `credentials_web.json`, `whatsapp-bot/auth/` e `dados/`.
- **Não logar conteúdo de mensagem nem compromisso.** Logs ficam só com metadados. `DEBUG_AGENTES=1` e `RETER_HISTORICO=1` são só para desenvolvimento, com dados fictícios.
- **Não ligar o LangSmith** com dados reais.
- **Scripts e testes não podem tocar o banco real.** Para forçar o SQLite temporário, defina `DATABASE_URL=""` antes de importar `app`. Remover a variável não basta, porque o `load_dotenv` volta a lê-la do `.env`.

## Git

- Trabalhe numa branch, nunca direto na `main`.
- Use mensagens no estilo do histórico: `feat: ...`, `refactor: ...`, `fix: ...`.
- Commit e push só quando pedirem.
