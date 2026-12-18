# Integração com o Google Calendar

**Descrição da integração:** quando o Secretário grava, altera ou cancela um compromisso pela tool `agenda` (`app/tools/agenda.py`), a mudança também vai para o Google Calendar do responsável que aceitou acompanhar, por `app/integrations/calendario.py`. Cada pessoa autoriza a própria agenda — não há conta de serviço escrevendo para todo mundo — e a resposta ao grupo só afirma que gravou quando a operação é confirmada.

## Autorização

A autorização usa **OAuth 2.0 Web** (não Desktop, porque o cuidador clica no link pelo celular, sem navegador local). O endpoint `GET /autorizar?convite=<convite>` em `app/routes/oauth.py` confere o convite e se o cuidador existe, monta um `Flow` do `google_auth_oauthlib` com o `credentials_web.json` (OAuth client "Web application" do Google Cloud, fora do repo) e devolve **302** direto para a tela de consentimento, com `access_type=offline` (garante `refresh_token`), `prompt=consent` e `state=<o mesmo convite>` para carregar a identidade de volta. O retorno cai em `GET /oauth2callback`, que confere o convite de novo, troca o `code` por token e chama `tokens.salvar(cuidador_id, creds)`.

**O convite é assinado** (`gerar_convite`/`ler_convite` em `app/integrations/calendario.py`): leva o id do cuidador e a validade (7 dias), com assinatura HMAC-SHA256 feita com `OAUTH_SEGREDO` do `.env`. Não dá para adivinhar nem trocar o cuidador na URL; convite alterado, vencido ou assinado com outra chave volta **400**. **O convite é de uso único:** `/autorizar` e `/oauth2callback` recusam (400, "Agenda ja conectada") quando o cuidador já tem token gravado, então o link para de valer assim que a agenda é conectada. Não há tabela de convites usados: se o token for apagado dentro dos 7 dias, o link antigo volta a valer, mas só conecta a agenda do mesmo cuidador. Um convite novo sai sempre que um compromisso do cuidador é gravado sem token. Trocar `OAUTH_SEGREDO` invalida todos os links já enviados (os tokens já salvos continuam valendo). **PKCE fica desligado** (`autogenerate_code_verifier = False`) porque `/autorizar` e `/oauth2callback` são requests separados, cada um cria um `Flow` próprio, e o `code_verifier` do primeiro nunca chegaria ao segundo; o client Web se autentica no token endpoint com o `client_secret`.

O token vive em `tokens_calendar` no mesmo banco dos compromissos (SQLite por padrão, Postgres por `DATABASE_URL`), pelo `app/database/tokens.py`. A chave é o **`cuidador_id`**: o cuidador é identificado pelo id do WhatsApp (LID), não pelo nome, então trocar o nome de exibição não perde o vínculo e duas pessoas com o mesmo nome não se confundem. Token expirado com `refresh_token` presente é renovado silenciosamente em `calendario._credenciais` e regravado. Se a renovação falha (`RefreshError`: o cuidador revogou o acesso na conta Google), o token é apagado (`tokens.apagar`) e o caso vira `TokenAusente`: o grupo recebe o link de autorização de novo, em vez de um erro sem saída. O escopo (`SCOPES`) fica em `app/config/configuracoes.py`.

## Criar

`calendario.criar_evento` chama `events.insert` no calendário `primary` do responsável, com duração padrão de 1h e fuso `America/Sao_Paulo`. O id devolvido pelo Google vai para a coluna `evento_calendar` do compromisso.

Antes de gravar, `calendario.conflita` chama `events.list` numa janela de 1h a partir do horário combinado:

- **com conflito:** a tool **não grava** no banco nem no Calendar e devolve texto pedindo outro horário;
- **sem conflito:** segue o fluxo normal (INSERT + `criar_evento` + gravação do `evento_calendar`);
- **sem token:** a checagem levanta `TokenAusente`, a tool grava só no banco e devolve `AVISO: Google Calendar NAO foi atualizado` com o link `/autorizar`.

Depois que a pessoa autoriza, `sincronizar_pendentes` (chamado pelo callback) busca os compromissos ativos com `evento_calendar IS NULL` em que esse cuidador é o responsável (`responsavel_id`), de qualquer grupo, cria no Calendar os sem conflito e cancela no banco os com conflito; a página "agenda conectada" mostra os totais.

## Alterar

`acao="alterar"` na tool:

| Situação | O que acontece |
| --- | --- |
| Horário novo (ou responsável novo) já ocupado na agenda | **nada muda**, nem no banco nem no Google; a tool devolve "Nao foi alterado: ... ja tem outro compromisso" |
| Mesmo responsável, evento já existe | `calendario.atualizar_evento` (`events.update`) com os dados novos |
| Responsável trocou | o evento é apagado da agenda antiga e criado na nova |
| Compromisso que nunca chegou ao Google | o evento é criado agora |
| Só mudou local ou outro campo | atualiza o evento sem consultar conflito |

Na checagem de conflito ao alterar, o próprio evento é ignorado (`conflita(..., ignorar_evento=...)`): senão, manter o horário e mudar só o local seria visto como conflito consigo mesmo.

## Cancelar

`acao="deletar"` marca o compromisso como `cancelado` no banco (a linha não é apagada) e chama `calendario.apagar_evento` (`events.delete`). Evento que já não existe no Google (404/410) conta como apagado.

## Quando o Google falha

Sem token (nunca autorizou ou revogou o acesso), erro de rede ou da API: o banco é atualizado mesmo assim e o retorno da tool traz `AVISO: Google Calendar NAO foi atualizado` — com o link de autorização quando falta token, e "O evento continua no Google Calendar" num cancelamento. O prompt do Secretário manda repassar o aviso ao grupo, e o guardrail impede que a resposta afirme a atualização no Google.

## Para rodar

`OAUTH_REDIRECT_URI` no `.env` (sem default, já que o Google exige HTTPS no `redirect_uri` — em dev usamos ngrok e cadastramos a mesma URL no OAuth client do Google Cloud) e `credentials_web.json` na raiz (bloqueado no `.gitignore`). O SQLite fica em WAL com `busy_timeout = 30000` em `app/database/banco.py` para evitar `database is locked` quando o callback escreve enquanto outro request está rodando.

## Fora do escopo por enquanto

Lembretes próprios (usamos os do Calendar), mais de um calendário por responsável (sempre `primary`), revogar token pelo app (a pessoa revoga em `myaccount.google.com/permissions`) e enviar o link no privado: hoje ele vai no grupo, então outro membro que clicar antes autoriza a própria agenda no lugar do cuidador (o uso único só fecha o link depois da primeira conexão).
