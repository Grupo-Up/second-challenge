"""Tool de agenda do Secretario: registrar, alterar e cancelar compromissos.

O agente escolhe a acao e passa os campos. Toda escrita e verificada aqui
antes de ir ao banco: quem preenche os argumentos e uma LLM e ela pode
inventar um valor para completar a chamada.

`contexto`/`situacao` trazem o grupo (`grupo_id`) e quem escreveu (`autor`,
`autor_id`): toda escrita fica no grupo da mensagem.
"""

import os
import re
import unicodedata
from datetime import date, datetime, timedelta
from typing import Any, Literal, Optional

from langchain_core.tools import tool
from pydantic import ValidationError

from app.database import compromissos, cuidadores, idosos
from app.integrations import calendario
from app.schemas.compromisso import (
    DIAS_DA_SEMANA,
    FORMATO_DATA,
    FORMATO_HORARIO,
    Compromisso,
    data_por_extenso,
    dia_da_semana,
    faltantes,
    hoje,
    horario_existe,
    problemas_de_formato,
)

FALHA = "Falha na operacao da agenda: "

# Gravar exige alguem que aceitou acompanhar: o sistema nao escolhe quem
# leva a pessoa idosa
SEM_RESPONSAVEL = (
    "sem responsavel confirmado: ninguem do grupo aceitou acompanhar. "
    "Pergunte ao grupo quem pode acompanhar antes de gravar"
)

ARGUMENTO_INVALIDO = (
    "Chamada recusada: argumento invalido. acao e registrar, alterar ou "
    "cancelar; compromisso_id e numero; data AAAA-MM-DD; horario HH:MM."
)

SEM_NOME_DO_IDOSO ="diga o nome da pessoa idosa: o grupo tem mais de uma ou nenhuma cadastrada"

# Inicio dos retornos que confirmam uma escrita no banco
SUCESSO = (
    "Compromisso criado",
    "Compromisso ja gravado",
    "Compromisso ativo ja existe",
    "Compromisso alterado",
    "Compromisso cancelado",
)

# Campos em que uma mensagem nova pode CONTRADIZER o combinado. Trocar o
# valor e remarcacao ou um segundo compromisso, e o sistema nao sabe
# distinguir os dois, entao pergunta. `responsavel` fica de fora: trocar
# quem acompanha e combinacao normal do grupo.
CAMPOS_EXCLUDENTES = ("tipo", "pessoa_idosa", "especialidade", "data", "horario", "local")

CONFIRMA_REMARCACAO = re.compile(
    r"\b(sim|isso|exato|confirmo|confirmado|positivo|"
    r"remarcad[ao]|remarcaram|remarcou|mudou|mudaram|alterou|alteraram|"
    r"e o mesmo|eh o mesmo|mesmo compromisso)\b",
    re.IGNORECASE,
)

# Respostas que negam: sao dois compromissos diferentes
NEGA_REMARCACAO = re.compile(
    r"\b(nao|outro|outra|diferente|segundo|segunda consulta|alem)\b",
    re.IGNORECASE,
)

# Campos que dizem de qual compromisso a mensagem fala
IDENTIFICAM = ("tipo", "especialidade")

# Compromisso em aberto sem mensagem por mais tempo que isso e descartado
HORAS_ESQUECIDO = 2

# Dia da semana citado na mensagem, sem acento; "segunda consulta" e ordinal, nao dia
DIAS_CITAVEIS = ("segunda", "terca", "quarta", "quinta", "sexta", "sabado", "domingo")
DIA_CITADO = re.compile(
    r"\b(" + "|".join(DIAS_CITAVEIS) + r")(?:-feira| feira)?\b"
    r"(?!\s+(?:consulta|vez|opiniao|via|dose|sessao|etapa|parte))"
)

# Ignorados ao comparar nomes: "Dona Helena", "vo Helena" e "tia Helena" sao Helena
TRATAMENTOS = {
    "dona", "seu", "sr", "sra", "senhor", "senhora", "vo", "vovo", "vova", "avo", "tio", "tia",
}

# Area e profissional: cardiologia/cardiologista/cardiologo, pediatria/pediatra
SUFIXOS = ("ista", "euta", "ia", "o", "a")

# Raiz minima depois de tirar o sufixo: palavra curta nao encolhe
RAIZ_MINIMA = 4


# ---------------------------------------------------------------------------
# Validacao e identidade
# ---------------------------------------------------------------------------


# Formato de _url_autorizar: a tool guarda o link e o Secretario o entrega por codigo
LINK_AUTORIZAR = re.compile(r"\S+/autorizar\?convite=\S+")

# Formato do retorno de horario ocupado (_criar e _alterar): resposta fixa no Secretario
HORARIO_OCUPADO = re.compile(
    r"^Nao foi (?P<acao>criado|alterado): (?P<responsavel>.+?) ja tem outro "
    r"compromisso no Google Calendar em (?P<data>\d{4}-\d{2}-\d{2}) as (?P<horario>\d{2}:\d{2})"
)


def _url_autorizar(cuidador_id) -> str:
    """Link assinado que o cuidador abre no celular para conectar a agenda.

    Deriva da `OAUTH_REDIRECT_URI` trocando o callback por `/autorizar`.
    """
    base = (os.environ.get("OAUTH_REDIRECT_URI") or "").strip()
    base = base.replace("/oauth2callback", "").rstrip("/")

    if not base:
        return "(configure OAUTH_REDIRECT_URI no .env)"

    convite = calendario.gerar_convite(cuidador_id)

    if not convite:
        return "(configure OAUTH_SEGREDO no .env)"

    return f"{base}/autorizar?convite={convite}"


def validar_data_horario(
    data: Optional[str], horario: Optional[str], permitir_passada: bool = False
) -> None:
    """Formato e data no passado. Levanta ValueError com o motivo.

    `permitir_passada`: leitura da agenda; so a escrita recusa data que ja passou.
    """
    if data is not None:
        if not FORMATO_DATA.match(data):
            raise ValueError("data deve estar no formato AAAA-MM-DD")

        try:
            dia = date.fromisoformat(data)
        except ValueError as erro:
            raise ValueError("data inexistente no calendario") from erro

        if not permitir_passada and dia < hoje():
            raise ValueError("nao e permitido usar uma data passada")

    if horario is not None:
        if not FORMATO_HORARIO.match(horario):
            raise ValueError("horario deve estar no formato HH:MM")
        if not horario_existe(horario):
            raise ValueError("horario inexistente")


def conferir_dia_da_semana(mensagem, data, base=None) -> None:
    """A mensagem cita um dia da semana e a data cai em outro. Levanta ValueError.

    A LLM converte "sexta" em data; o codigo confere. `base`: data da mensagem.
    """
    if not mensagem or not data:
        return

    citados = {m.group(1) for m in DIA_CITADO.finditer(_sem_acento(mensagem).lower())}

    # Nenhum ou mais de um ("de quarta para sexta"): nao da para saber qual e a data
    if len(citados) != 1:
        return

    try:
        dia = date.fromisoformat(str(data))
        referencia = date.fromisoformat(str(base)) if base else hoje()
    except ValueError:
        return

    alvo = DIAS_CITAVEIS.index(citados.pop())

    if dia.weekday() == alvo:
        return

    nome = DIAS_DA_SEMANA[alvo]
    proxima = referencia + timedelta(days=(alvo - referencia.weekday()) % 7)
    raise ValueError(
        f"a mensagem fala em {nome}, mas {data} cai em {dia_da_semana(data)}. "
        f"A {nome} mais proxima a partir de hoje e {proxima.isoformat()}; se a "
        f"mensagem fala de outra semana, use a {nome} dessa semana. Se a "
        "mensagem traz data e dia da semana que nao batem, pergunte ao grupo"
    )


def _faltando(**campos) -> list[str]:
    return [nome for nome, valor in campos.items() if not valor]


def _linha(valores: tuple[Any, ...]) -> str:
    return ", ".join(str(valor) for valor in valores)


def _sem_acento(texto) -> str:
    return unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode("ascii")


def _palavras(nome) -> set[str]:
    """Palavras do nome, sem acento, caixa nem tratamento."""
    return set(re.findall(r"[a-z0-9]+", _sem_acento(nome).lower())) - TRATAMENTOS


def nomes_batem(a, b) -> bool:
    """Mesma pessoa: as palavras de um nome estao todas no outro ("Helena" e "Helena Souza")."""
    pa, pb = _palavras(a), _palavras(b)
    return bool(pa) and bool(pb) and (pa <= pb or pb <= pa)


def idosos_com_nome(grupo_id, nome) -> Optional[list[dict]]:
    """Idosos do grupo que o nome indica. None se o nome e so tratamento ("vo") ou vazio."""
    if not _palavras(nome):
        return None

    return [idoso for idoso in idosos.listar_do_grupo(grupo_id) if nomes_batem(nome, idoso["nome"])]


def _idoso_do_grupo(grupo_id, nome) -> Optional[dict]:
    """Idoso cadastrado que corresponde ao nome; sem nome, o unico do grupo, se houver um so."""
    casados = idosos_com_nome(grupo_id, nome)

    if casados is None:
        casados = idosos.listar_do_grupo(grupo_id)

    return casados[0] if len(casados) == 1 else None


def _identificar_idoso(grupo_id, dados: dict, preencher: bool) -> None:
    """Troca `pessoa_idosa` pelo nome cadastrado e guarda `idoso_id`.

    `preencher`: sem nome na mensagem, usa o unico idoso do grupo. Nome so de
    tratamento ("vo") que nao identifica ninguem vira ausente.
    """
    nome = dados.get("pessoa_idosa")

    if not nome and not preencher:
        return

    idoso = _idoso_do_grupo(grupo_id, nome)

    if idoso:
        dados["pessoa_idosa"] = idoso["nome"]
        dados["idoso_id"] = idoso["id"]
    elif not _palavras(nome):
        dados["pessoa_idosa"] = None
        dados.pop("idoso_id", None)
    else:
        # Nome novo: o idoso e cadastrado ao gravar
        dados.pop("idoso_id", None)


def chave_do_autor(contexto) -> str:
    """Identifica quem escreveu. Sem id do WhatsApp (chamada direta a API), usa o nome."""
    autor = contexto.get("autor")

    if contexto.get("autor_id"):
        return contexto["autor_id"]

    if autor:
        return "nome:" + "_".join(sorted(_palavras(autor)))

    return "desconhecido"


def _cuidador_do_autor(contexto) -> int:
    """Cadastro de quem escreveu."""
    return cuidadores.obter_ou_criar(chave_do_autor(contexto), contexto.get("autor"))


# ---------------------------------------------------------------------------
# Fusao com o que o grupo ja combinou
# ---------------------------------------------------------------------------


def confirma_remarcacao(texto):
    """A mensagem confirma que foi remarcacao do mesmo compromisso?

    True, False ou None quando nao responde. A negativa vem primeiro:
    "nao, e outro exame" tem "outro" e nao pode virar confirmacao.
    """
    if not texto:
        return None

    # Sem acento: "não" do celular vira "nao" e a negativa e achada
    texto = _sem_acento(texto)

    if NEGA_REMARCACAO.search(texto):
        return False

    if CONFIRMA_REMARCACAO.search(texto):
        return True

    return None


def fundir(compromisso, extracao, pendente=None, mensagem=None, encerrado=False, livres=()) -> dict:
    """Junta os dados da mensagem nova ao compromisso em aberto.

    Campo informado entra; campo nulo preserva o anterior. Se a mensagem
    CONTRADIZ um campo ja preenchido, nao funde: devolve o conflito e guarda
    a extracao em `pendente`, a espera de o grupo dizer se foi remarcacao.
    `livres`: campos que o valor novo substitui sem conflito.
    """
    # Compromisso anterior encerrado: a mensagem nova comeca do zero
    anterior = {} if encerrado else (compromisso or {})
    extracao = extracao or {}
    pendente = pendente or {}

    def aplicar(base, novo):
        """Copia sobre a base o que `novo` informa, ignorando nulos."""
        for campo, valor in novo.items():
            # `remarcacao` descreve a mensagem, nao o compromisso
            if campo != "remarcacao" and valor not in (None, ""):
                base[campo] = valor

        return base

    # Duas vias: o agente marca `remarcacao` quando a mensagem diz que
    # mudou; o regex reconhece a confirmacao a uma pergunta do assistente
    confirmou = confirma_remarcacao(mensagem) if pendente else None
    remarcou = bool(extracao.get("remarcacao")) or confirmou is True

    base = dict(anterior)

    # Confirmacao nao repete o dado novo: ele vem do pendente
    if remarcou and pendente:
        base = aplicar(base, pendente)

    conflitos = [
        campo
        for campo in CAMPOS_EXCLUDENTES
        if campo not in livres
        and base.get(campo)
        and extracao.get(campo)
        and not equivalentes(campo, base[campo], extracao[campo])
    ]

    if conflitos and not remarcou:
        return {"conflitos": conflitos, "pendente": extracao}

    fundido = aplicar(base, extracao)
    fundido["classificacao"] = "cuidado"

    return {
        "compromisso": fundido,
        "conflitos": [],
        "pendente": None,
        "encerrado": False,
    }


# ---------------------------------------------------------------------------
# Compromissos em aberto: um por cuidador
# ---------------------------------------------------------------------------


def _raiz(palavra) -> str:
    palavra = palavra.removesuffix("s")

    for sufixo in SUFIXOS:
        if palavra.endswith(sufixo) and len(palavra) - len(sufixo) >= RAIZ_MINIMA:
            return palavra[: -len(sufixo)]

    return palavra


def equivalentes(campo, a, b) -> bool:
    """Mesmo valor. Em tipo e especialidade, pela raiz: "cardiologia" e "Cardiologista" batem."""
    if campo not in IDENTIFICAM:
        return str(a).strip().lower() == str(b).strip().lower()

    def raizes(valor):
        return [_raiz(p) for p in re.findall(r"[a-z0-9]+", _sem_acento(valor).lower())]

    return raizes(a) == raizes(b)


def _casa(compromisso, extracao) -> bool:
    """Mesmo compromisso: tipo e especialidade nao divergem e ao menos um coincide."""
    coincide = False

    for campo in IDENTIFICAM:
        atual, novo = (compromisso or {}).get(campo), extracao.get(campo)

        if atual and novo:
            if not equivalentes(campo, atual, novo):
                return False
            coincide = True

    return coincide


def escolher_vaga(abertos: dict, chave: str, extracao: dict) -> list[str]:
    """Em qual compromisso aberto a mensagem entra.

    Devolve uma chave, ou varias quando nao da para saber: ai o grupo e
    perguntado. Quem nao tem compromisso proprio e so responde ("eu levo",
    "as 16h") completa o de outra pessoa.
    """
    propria = abertos.get(chave)
    outros = [k for k in abertos if k != chave]

    if any(extracao.get(campo) for campo in IDENTIFICAM):
        casados = [k for k in outros if _casa(abertos[k].get("compromisso"), extracao)]

        # Cita o compromisso de outra pessoa, nao o proprio
        if propria and len(casados) == 1 and not _casa(propria.get("compromisso"), extracao):
            return casados
        if propria or not casados:
            return [chave]
        return casados

    if propria or not outros:
        return [chave]

    return outros


def visiveis(abertos: dict, chave: str) -> list[dict]:
    """Compromissos que a mensagem pode completar: o de quem escreveu ou, sem ele, os dos outros."""
    vagas = [abertos[chave]] if chave in abertos else list(abertos.values())
    return [vaga["compromisso"] for vaga in vagas if vaga.get("compromisso")]


def vaga_pendente(abertos: dict, chave: str) -> Optional[str]:
    """Vaga com pergunta de remarcacao em aberto: a de quem escreveu ou a unica do grupo."""
    if (abertos.get(chave) or {}).get("pendente"):
        return chave

    com_pendente = [k for k, vaga in abertos.items() if vaga.get("pendente")]
    return com_pendente[0] if len(com_pendente) == 1 else None


def guardar_vaga(situacao: dict, chave: str) -> None:
    """Grava na vaga o compromisso e o pendente que a mensagem deixou."""
    situacao["abertos"][chave] = {
        "compromisso": situacao.get("compromisso"),
        "pendente": situacao.get("pendente"),
        # Hora do relogio: a data da mensagem nao tem hora
        "atualizado": datetime.now().isoformat(timespec="minutes"),
        # A agenda do responsavel recusou data e horario: os proximos substituem
        "horario_recusado": bool(situacao.get("horario_recusado")),
    }


def _como_data(valor) -> Optional[date]:
    try:
        return date.fromisoformat(str(valor)[:10])
    except ValueError:
        return None


def _como_momento(valor) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(str(valor))
    except ValueError:
        return None


def vigentes(abertos: dict, data_mensagem=None, agora=None) -> dict:
    """Tira os compromissos esquecidos: data que ja passou ou parado ha mais de HORAS_ESQUECIDO."""
    referencia = _como_data(data_mensagem) or hoje()
    agora = agora or datetime.now()
    mantidos = {}

    for chave, vaga in (abertos or {}).items():
        data = _como_data((vaga.get("compromisso") or {}).get("data"))
        atualizado = _como_momento(vaga.get("atualizado"))

        if data and data < referencia:
            continue
        if atualizado and agora - atualizado > timedelta(hours=HORAS_ESQUECIDO):
            continue

        mantidos[chave] = vaga

    return mantidos


def resumo_curto(compromisso) -> str:
    """'consulta de cardiologia, 07 de dezembro de 2099': para perguntar qual."""
    compromisso = compromisso or {}
    partes = [compromisso.get("tipo") or "compromisso"]

    if compromisso.get("especialidade"):
        partes[0] += f" de {compromisso['especialidade']}"

    if compromisso.get("data"):
        partes.append(data_por_extenso(compromisso["data"]))

    return ", ".join(partes)


def completo(compromisso) -> bool:
    """Tem os obrigatorios e alguem que aceitou acompanhar."""
    compromisso = compromisso or {}
    return not faltantes(compromisso) and bool(compromisso.get("responsavel"))


def descrever(compromisso) -> str:
    """Campos do compromisso em texto, com a data ja por extenso. Sem ids internos."""
    partes = []

    for campo in ("tipo", "pessoa_idosa", "especialidade", "data", "horario", "local", "responsavel"):
        valor = (compromisso or {}).get(campo)

        # Com o dia da semana: o grupo ve se "quinta" virou mesmo uma quinta
        if campo == "data" and valor:
            extenso = ", ".join(filter(None, (dia_da_semana(valor), data_por_extenso(valor))))
            valor = f"{valor} ({extenso})"

        partes.append(f"{campo}={valor if valor else 'nao informado'}")

    return "Compromisso: " + "; ".join(partes) + "."


# ---------------------------------------------------------------------------
# Escrita no banco e no Calendar
# ---------------------------------------------------------------------------


def _evento(dados) -> dict:
    """Campos do evento no Google, a partir do compromisso."""
    return {
        campo: dados.get(campo)
        for campo in ("responsavel", "tipo", "pessoa_idosa", "data", "horario", "especialidade", "local")
    }


def executar(
    acao: str,
    contexto: dict,
    compromisso_id: Optional[int] = None,
    tipo: Optional[str] = None,
    pessoa_idosa: Optional[str] = None,
    especialidade: Optional[str] = None,
    data: Optional[str] = None,
    horario: Optional[str] = None,
    local: Optional[str] = None,
    autor_acompanha: bool = False,
) -> str:
    """Altera ou cancela um compromisso gravado no grupo. Devolve o texto para o agente."""
    try:
        if acao == "alterar":
            conferir_dia_da_semana(contexto.get("mensagem"), data, contexto.get("data_mensagem"))
            return _alterar(
                contexto, compromisso_id, tipo, pessoa_idosa, especialidade,
                data, horario, local, autor_acompanha,
            )

        if acao == "cancelar":
            return _cancelar(contexto, compromisso_id)
    except ValueError as erro:
        return f"{FALHA}{erro}"
    except Exception as erro:
        # So o tipo: a mensagem do banco pode trazer o conteudo da linha.
        print(f"[agenda] erro: {type(erro).__name__}", flush=True)
        return f"{FALHA}{type(erro).__name__}"

    return "Acao invalida. Use registrar, alterar ou cancelar."


def _criar(grupo_id, dados: dict) -> str:
    """Grava um compromisso completo, com `idoso_id` e `responsavel_id` ja resolvidos."""
    validar_data_horario(dados["data"], dados["horario"])

    # Horario ocupado na agenda do responsavel: nada e criado. Sem token
    # nao da para checar; a checagem roda no sincronizar_pendentes.
    try:
        if calendario.conflita(dados["responsavel_id"], dados["data"], dados["horario"]):
            return (
                f"Nao foi criado: {dados['responsavel']} ja tem outro compromisso "
                f"no Google Calendar em {dados['data']} as {dados['horario']}. Sugira outro "
                f"horario ao grupo."
            )
    except calendario.TokenAusente:
        pass
    except Exception as erro:
        # Falha de rede ao consultar nao impede a gravacao no banco
        print("falha ao checar conflito no Calendar:", type(erro).__name__, flush=True)

    existente, criado = compromissos.inserir_se_novo(
        grupo_id, dados["idoso_id"], dados["responsavel_id"], dados["tipo"],
        dados.get("especialidade"), dados["data"], dados["horario"], dados.get("local"),
    )

    if existente:
        # Ja esta no Calendar: nada a fazer. Se nao esta, uma tentativa
        # anterior falhou e segue para criar o evento.
        if existente[1]:
            return f"Compromisso ativo ja existe com id {existente[0]}."
        compromisso_id = existente[0]
    else:
        compromisso_id = criado[0]

    # O banco ja commitou. Falha no Calendar nao desfaz o registro.
    extra = _agendar_calendar(compromisso_id, dados)

    if criado is None:
        base = f"Compromisso ja gravado reagendado no Calendar: id {compromisso_id}."
    else:
        base = f"Compromisso criado: {_linha(criado)}"

    return f"{base} {extra}".strip() if extra else base


def _agendar_calendar(compromisso_id, dados) -> str:
    """Cria o evento no Google Calendar e grava o id no banco.

    Devolve "" quando deu certo, ou o aviso com o link quando o responsavel
    ainda nao conectou a agenda. Outros erros sao logados pelo tipo; o
    `evento_calendar` fica nulo e o proximo registro igual tenta de novo.
    """
    try:
        evento_id = calendario.criar_evento(cuidador_id=dados["responsavel_id"], **_evento(dados))
    except calendario.TokenAusente:
        # Prefixo claro para a LLM nao afirmar que gravou no Google
        return (
            f"AVISO: Google Calendar NAO foi atualizado. {dados['responsavel']} "
            f"ainda nao autorizou. Peca que abra este link para "
            f"conectar a agenda: {_url_autorizar(dados['responsavel_id'])}"
        )
    except Exception as erro:
        print("falha ao criar evento no Calendar:", type(erro).__name__, flush=True)
        return ""

    try:
        compromissos.gravar_evento_calendar(compromisso_id, evento_id)
    except Exception as erro:
        print("falha ao gravar evento_calendar:", type(erro).__name__, flush=True)

    return ""


def _alterar(contexto, compromisso_id, tipo, pessoa_idosa, especialidade, data, horario, local, autor_acompanha=False) -> str:
    if compromisso_id is None:
        raise ValueError("compromisso_id e obrigatorio para alterar")

    ausentes = _faltando(tipo=tipo, pessoa_idosa=pessoa_idosa, data=data, horario=horario)

    if ausentes:
        raise ValueError("campos obrigatorios ausentes: " + ", ".join(ausentes))

    validar_data_horario(data, horario)

    grupo_id = contexto["grupo_id"]
    atual = compromissos.buscar_ativo(grupo_id, compromisso_id)

    if atual is None:
        return f"Compromisso ativo nao encontrado: id {compromisso_id}."

    # Quem escreveu assume; senao fica quem ja acompanhava
    if autor_acompanha and contexto.get("autor"):
        responsavel_id, responsavel = _cuidador_do_autor(contexto), contexto["autor"]
    elif atual["responsavel_id"]:
        responsavel_id, responsavel = atual["responsavel_id"], atual["responsavel"]
    else:
        raise ValueError(SEM_RESPONSAVEL)

    idoso = _idoso_do_grupo(grupo_id, pessoa_idosa)

    if idoso:
        idoso_id, pessoa_idosa = idoso["id"], idoso["nome"]
    elif _palavras(pessoa_idosa):
        idoso_id = idosos.criar(grupo_id, pessoa_idosa)
    else:
        raise ValueError(SEM_NOME_DO_IDOSO)

    mesmo_responsavel = responsavel_id == atual["responsavel_id"]
    mudou_horario = (data, horario) != (str(atual["data"]), str(atual["horario"])[:5])

    # Horario novo ocupado na agenda do responsavel: nada e alterado
    if mudou_horario or not mesmo_responsavel:
        try:
            ignorar = atual["evento_calendar"] if mesmo_responsavel else None

            if calendario.conflita(responsavel_id, data, horario, ignorar_evento=ignorar):
                return (
                    f"Nao foi alterado: {responsavel} ja tem outro compromisso "
                    f"no Google Calendar em {data} as {horario}. Sugira outro "
                    f"horario ao grupo."
                )
        except calendario.TokenAusente:
            pass
        except Exception as erro:
            print("falha ao checar conflito no Calendar:", type(erro).__name__, flush=True)

    alterado = compromissos.alterar(
        grupo_id, compromisso_id, idoso_id, responsavel_id, tipo, especialidade,
        data, horario, local,
    )

    if alterado is None:
        return f"Compromisso ativo nao encontrado: id {compromisso_id}."

    novo = {
        "responsavel_id": responsavel_id, "responsavel": responsavel, "tipo": tipo,
        "pessoa_idosa": pessoa_idosa, "especialidade": especialidade, "data": data,
        "horario": horario, "local": local,
    }
    extra = _atualizar_calendar(compromisso_id, atual, novo, mesmo_responsavel)
    base = f"Compromisso alterado: {_linha(alterado)}"

    return f"{base} {extra}" if extra else base


def _aviso_calendar(responsavel, cuidador_id, erro) -> str:
    """Texto para a resposta da tool quando o Google nao confirmou a mudanca."""
    if isinstance(erro, calendario.TokenAusente):
        return (
            f"AVISO: Google Calendar NAO foi atualizado. {responsavel} ainda "
            f"nao autorizou. Link para conectar a agenda: {_url_autorizar(cuidador_id)}"
        )

    print("falha no Google Calendar:", type(erro).__name__, flush=True)
    return "AVISO: Google Calendar NAO foi atualizado. Tente de novo mais tarde."


def _atualizar_calendar(compromisso_id, atual, novo, mesmo_responsavel) -> str:
    """Leva a alteracao ao Google. Devolve "" ou o AVISO de que nao foi."""
    evento = atual["evento_calendar"]

    if evento and mesmo_responsavel:
        try:
            calendario.atualizar_evento(
                cuidador_id=novo["responsavel_id"], evento_id=evento, **_evento(novo)
            )
        except Exception as erro:
            return _aviso_calendar(novo["responsavel"], novo["responsavel_id"], erro)
        return ""

    # Trocou de responsavel: sai da agenda antiga e entra na nova
    if evento:
        try:
            calendario.apagar_evento(atual["responsavel_id"], evento)
        except Exception as erro:
            aviso = _aviso_calendar(atual["responsavel"], atual["responsavel_id"], erro)
            return f"{aviso} O evento antigo continua na agenda de {atual['responsavel']}."

        compromissos.gravar_evento_calendar(compromisso_id, None)

    return _agendar_calendar(compromisso_id, novo)


def _cancelar(contexto, compromisso_id) -> str:
    if compromisso_id is None:
        raise ValueError("compromisso_id e obrigatorio para cancelar")

    grupo_id = contexto["grupo_id"]
    atual = compromissos.buscar_ativo(grupo_id, compromisso_id)

    # Cancela em vez de apagar: o historico do combinado nao some por um id errado
    cancelado = compromissos.cancelar(compromisso_id, grupo_id)

    if cancelado is None:
        return f"Compromisso ativo nao encontrado: id {compromisso_id}."

    base = f"Compromisso cancelado: {_linha(cancelado)}"

    if not (atual and atual["evento_calendar"] and atual["responsavel_id"]):
        return base

    try:
        calendario.apagar_evento(atual["responsavel_id"], atual["evento_calendar"])
    except Exception as erro:
        aviso = _aviso_calendar(atual["responsavel"], atual["responsavel_id"], erro)
        return f"{base} {aviso} O evento continua no Google Calendar."

    return base


# ---------------------------------------------------------------------------
# A tool que o Secretario recebe
# ---------------------------------------------------------------------------


def registrar(situacao: dict, autor_acompanha: bool = False, **campos) -> str:
    """Valida os dados da mensagem, funde com o combinado e grava se completo.

    `situacao` e o estado do grupo nesta mensagem (grupo_id, autor, autor_id,
    abertos, mensagem, data_mensagem). E atualizado aqui; o Secretario devolve
    ao grafo. `compromisso` e `pendente` ficam com o compromisso escolhido.
    `autor_acompanha`: quem escreveu aceitou acompanhar.
    """
    # Nova tentativa depois de gravar: nao mexe no estado. O prefixo esta em SUCESSO.
    if situacao.get("gravou"):
        return "Compromisso ja gravado nesta mensagem. Nada a fazer: redija a resposta."

    try:
        extracao = Compromisso(**campos, classificacao="cuidado").model_dump()
    except ValidationError as erro:
        nomes = ", ".join(str(e["loc"][0]) for e in erro.errors())
        return f"{FALHA}campos invalidos: {nomes}. Deixe nulo o que a mensagem nao informa."

    problemas = problemas_de_formato(extracao)

    if problemas:
        return (
            f"{FALHA}" + "; ".join(problemas) + ". Use AAAA-MM-DD e HH:MM, "
            "ou deixe nulo o que a mensagem nao informa."
        )

    try:
        conferir_dia_da_semana(situacao.get("mensagem"), extracao.get("data"), situacao.get("data_mensagem"))
    except ValueError as erro:
        return f"{FALHA}{erro}"

    grupo_id = situacao["grupo_id"]

    # Responsavel so pode ser quem escreveu: nome e id vem do WhatsApp, nao da LLM
    if autor_acompanha and situacao.get("autor"):
        extracao["responsavel"] = situacao["autor"]
        extracao["responsavel_id"] = _cuidador_do_autor(situacao)

    # Nome cadastrado antes de fundir: "Dona Helena" e "Helena" nao viram conflito
    _identificar_idoso(grupo_id, extracao, preencher=False)

    # Cada cuidador tem o seu compromisso em aberto: o codigo escolhe em qual a mensagem entra
    abertos = situacao.setdefault("abertos", {})
    escolhidas = escolher_vaga(abertos, chave_do_autor(situacao), extracao)

    if len(escolhidas) > 1:
        situacao["ambiguo"] = [abertos[chave]["compromisso"] for chave in escolhidas]
        return (
            "Nada foi gravado: a mensagem pode ser de mais de um compromisso "
            "em aberto. Pergunte ao grupo de qual se trata."
        )

    alvo = escolhidas[0]
    vaga = abertos.get(alvo) or {}
    situacao["compromisso"] = vaga.get("compromisso")
    situacao["pendente"] = vaga.get("pendente")
    situacao["horario_recusado"] = vaga.get("horario_recusado", False)

    # Horario recusado pela agenda do responsavel: o novo nao e contradicao
    livres = ("data", "horario") if situacao["horario_recusado"] else ()

    resultado = fundir(
        situacao["compromisso"], extracao, situacao["pendente"], situacao.get("mensagem"),
        livres=livres,
    )
    situacao.update(resultado)

    if not resultado["conflitos"] and (extracao.get("data") or extracao.get("horario")):
        situacao["horario_recusado"] = False

    guardar_vaga(situacao, alvo)

    if resultado["conflitos"]:
        return (
            "Nada foi gravado: a mensagem contradiz o combinado em "
            + ", ".join(resultado["conflitos"])
            + ". Pergunte ao grupo se e remarcacao ou outro compromisso."
        )

    compromisso = situacao["compromisso"]
    _identificar_idoso(grupo_id, compromisso, preencher=True)

    resumo = descrever(compromisso)
    ausentes = faltantes(compromisso)

    if ausentes:
        return (
            f"Dados guardados, nada gravado na agenda. {resumo} "
            f"Ainda falta: {', '.join(ausentes)}. Pergunte ao grupo."
        )

    if not compromisso.get("responsavel_id"):
        return f"Dados guardados, nada gravado na agenda. {resumo} {SEM_RESPONSAVEL}."

    # Primeiro compromisso deste idoso no grupo: cadastra
    if not compromisso.get("idoso_id"):
        compromisso["idoso_id"] = idosos.criar(grupo_id, compromisso["pessoa_idosa"])

    try:
        retorno = _criar(grupo_id, compromisso)
    except ValueError as erro:
        retorno = f"{FALHA}{erro}"
    except Exception as erro:
        print(f"[agenda] erro: {type(erro).__name__}", flush=True)
        retorno = f"{FALHA}{type(erro).__name__}"

    if retorno.startswith(SUCESSO):
        situacao["gravou"] = True
        situacao["encerrado"] = True
        # Gravado: sai dos abertos; o dos outros cuidadores continua
        abertos.pop(alvo, None)
    elif HORARIO_OCUPADO.match(retorno):
        situacao["horario_recusado"] = True
        guardar_vaga(situacao, alvo)

    # Compromisso novo: o grafo procura preparos no Guia
    if retorno.startswith("Compromisso criado"):
        situacao["recem_gravado"] = dict(compromisso)

    return f"{retorno} {resumo}"


def criar_ferramenta(situacao: dict):
    """A tool `agenda` ligada ao grupo e ao estado desta mensagem."""

    @tool
    def agenda(
        acao: Literal["registrar", "alterar", "cancelar"],
        compromisso_id: Optional[int] = None,
        tipo: Optional[str] = None,
        pessoa_idosa: Optional[str] = None,
        especialidade: Optional[str] = None,
        data: Optional[str] = None,
        horario: Optional[str] = None,
        local: Optional[str] = None,
        autor_acompanha: bool = False,
        remarcacao: bool = False,
    ) -> str:
        """Registra, altera ou cancela compromissos de cuidado da pessoa idosa.

        registrar: so os dados da mensagem; o sistema junta com o combinado e grava quando completo e com responsavel.
        alterar: compromisso ja gravado; compromisso_id e todos os campos.
        cancelar: compromisso ja gravado; compromisso_id.
        autor_acompanha: quem escreveu aceitou acompanhar. data AAAA-MM-DD, horario HH:MM.
        """
        campos = {
            "tipo": tipo, "pessoa_idosa": pessoa_idosa,
            "especialidade": especialidade, "data": data, "horario": horario,
            "local": local, "autor_acompanha": autor_acompanha,
        }

        if acao == "registrar":
            retorno = registrar(situacao, remarcacao=remarcacao, **campos)
        else:
            retorno = executar(acao, situacao, compromisso_id, **campos)

            if retorno.startswith(SUCESSO):
                situacao["gravou"] = True

        # O que a tool confirmou nesta mensagem: o guardrail so deixa a resposta afirmar isso
        confirmadas = situacao.setdefault("confirmadas", set())
        if acao == "registrar" and not retorno.startswith(FALHA):
            confirmadas.add("registrar")
        if retorno.startswith("Compromisso alterado"):
            confirmadas.add("alterado")
        if retorno.startswith("Compromisso cancelado"):
            confirmadas.add("cancelado")

        situacao["gravacao"] = retorno

        # Link para conectar o Google: nao depende de a LLM repassar
        link = LINK_AUTORIZAR.search(retorno)
        if link:
            situacao["link_autorizacao"] = link.group()

        # Agenda do responsavel ocupada: quem esta ocupado e ele, nao a pessoa idosa
        ocupado = HORARIO_OCUPADO.match(retorno)
        if ocupado:
            situacao["horario_ocupado"] = ocupado.groupdict()

        return retorno

    # Argumento fora do schema volta como texto para a LLM corrigir, sem excecao
    agenda.handle_validation_error = ARGUMENTO_INVALIDO
    return agenda
