# Agentes e tools

Referência rápida dos agentes e das ferramentas que cada um usa. Funcionamento completo em [`ARQUITETURA.md`](ARQUITETURA.md).

## Agentes

| Agente | Arquivo | O que faz | Tools | Guardrails | Escreve? |
| --- | --- | --- | --- | --- | --- |
| **Roteador** | `app/agents/roteador.py` | Decide quem atende a mensagem: `secretario`, `especialista` ou `esclarecer` | nenhuma | `validar_rota`: exatamente uma rota válida; senão, `esclarecer` | não |
| **Secretário** | `app/agents/secretario.py` | Registra, completa, altera e cancela compromissos; pergunta o que falta e redige a resposta ao grupo | `agenda`, `consultar_agenda` | `validar_resposta`: não afirma gravação, alteração ou cancelamento sem a tool confirmar, não expõe id, não responde vazio | **sim, o único** |
| **Especialista** | `app/agents/especialista.py` | Responde dúvidas de cuidado (Guia do Cuidador) e perguntas sobre a agenda; busca preparos depois de um compromisso novo | `pega_contexto`, `consultar_agenda` | `validar_orientacao`: cita a página ou admite "não sei"; `validar_andamento`: não inventa data nem horário; `verificar_medicacao`: sem dose nem prescrição. Cada fonte usada aplica o seu; com as duas, os dois | não |

Nós do grafo que não são agentes (`app/graph/grafo.py`):

| Nó | O que faz |
| --- | --- |
| `esclarecer` | Resposta fixa, sem LLM, quando nenhum agente atende: o que o assistente faz, com exemplos |
| `preparos` | Passagem única pelo Especialista depois que o Secretário cria um compromisso; acrescenta à resposta o preparo indicado no Guia, se houver |
| `limpar` | Guarda a troca no histórico do grupo e descarta o texto cru |

## Tools

| Tool | Arquivo | Quem usa | O que faz | Lê ou escreve |
| --- | --- | --- | --- | --- |
| **`agenda`** | `app/tools/agenda.py` | Secretário | Três ações (abaixo) | **escreve**: banco e Google Calendar |
| **`consultar_agenda`** | `app/tools/consultar_agenda.py` | Secretário e Especialista | Lista compromissos ativos **do grupo da mensagem**, com filtros opcionais por id, pessoa idosa, data (um dia) ou `de`/`ate` (período). Sem data, período nem id, só de hoje em diante; data passada é aceita na leitura. O nome é casado com o cadastro do grupo sem tratamento ("Dona Helena" acha Helena); nome que não aponta um idoso só devolve os cadastrados | só lê |
| **`pega_contexto`** | `app/tools/pega_contexto.py` | Especialista | Busca os 4 trechos mais próximos no Guia do Cuidador, cada um com `[Página N]` | só lê |

### Ações da `agenda`

| Ação | O que faz |
| --- | --- |
| `registrar` | Recebe os dados que a mensagem trouxe; valida, identifica a pessoa idosa do grupo ("a vó" = a única cadastrada), funde com o compromisso em aberto, aponta o que falta e grava quando está completo e com responsável confirmado (só quem escreveu pode assumir) |
| `alterar` | Muda um compromisso gravado, pelo id; atualiza o evento no Google, ou recusa se o horário novo estiver ocupado |
| `deletar` | Cancela no banco (marca `cancelado`, sem apagar a linha) e apaga o evento no Google |

## Quem chama o quê

```text
Roteador      → (nenhuma tool)
Secretário    → agenda (registrar / alterar / deletar), consultar_agenda
Especialista  → pega_contexto, consultar_agenda
```

## Fluxo

```text
!cuidador <mensagem>
      │
  Roteador ──┬──► Secretário ──► (preparos, se gravou compromisso novo) ──┐
             ├──► Especialista ───────────────────────────────────────────┼──► limpar ──► resposta
             └──► esclarecer ─────────────────────────────────────────────┘
```
