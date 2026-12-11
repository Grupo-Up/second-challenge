"""Agente Roteador: decide qual agente atende a mensagem do grupo. Nao responde ao grupo."""

import re
import unicodedata

from app.agents.especialista import aviso_de_urgencia
from app.config.configuracoes import MAX_TENTATIVAS
from app.config.modelo_llm import obter_llm
from app.memory.historico import formatar
from app.tools.agenda import confirma_remarcacao

ROTAS = ("secretario", "especialista", "esclarecer")

# Contexto minimo: o bastante para "eu levo ela" e "sim, foi remarcado"
FALAS_DO_HISTORICO = 4

# Atalhos sem LLM (texto sem acento e minusculo)
# Quem assume o compromisso em aberto: "eu levo ela", "pode deixar"
ASSUME = re.compile(
    r"\b(eu (levo|acompanho|vou junto|vou com|posso levar|posso acompanhar)|pode deixar)\b"
)

# So cumprimento ou agradecimento, nada mais
CUMPRIMENTO = re.compile(
    r"((oi+|ola|bom dia|boa tarde|boa noite|tudo bem|tudo bom|obrigad[oa]|valeu)[\s!.,?]*)+"
)

# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------

PERSONA = (
    "Voce e o Roteador de um assistente de grupo familiar que apoia o "
    "cuidado de uma pessoa idosa. Voce nao responde ao grupo: so decide "
    "qual agente atende a mensagem."
)

PROMPT_ROTEADOR = (
    "Mensagem do grupo: '{mensagem}'\n\n"
    "Ha compromisso de cuidado em aberto neste grupo: {aberto}.\n"
    "O assistente perguntou ao grupo se uma informacao era remarcacao e "
    "espera resposta: {pendente}.\n"
    "{historico}\n"
    "Escolha UMA rota:\n"
    "- secretario: a mensagem combina, completa, corrige, remarca ou "
    "cancela um compromisso de cuidado da pessoa idosa (consulta, exame, "
    "retorno, vacina, fisioterapia, terapia, cirurgia, internacao, "
    "medicacao); informa quem acompanha ('eu levo ela'); ou responde a "
    "uma pergunta do assistente sobre esse compromisso. Se ha compromisso "
    "em aberto e a mensagem e curta - so um nome, uma data, um horario ou "
    "um local -, e a resposta ao assistente: secretario. Pedido para "
    "cancelar, desmarcar ou mudar compromisso ja marcado tambem e "
    "secretario, mesmo sem compromisso em aberto.\n"
    "- especialista: a mensagem pergunta algo - duvida sobre o cuidado da "
    "pessoa idosa (saude, alimentacao, quedas, higiene, comportamento) ou "
    "sobre a agenda dela ('quando e a consulta?', 'quem vai levar?', 'o "
    "que esta combinado?'), mesmo com compromisso em aberto. Relato de "
    "sintoma, piora, queda ou mal-estar da pessoa idosa tambem e "
    "especialista, mesmo sem pergunta ('ela ficou roxa', 'ta toda mole').\n"
    "- esclarecer: cumprimento, conversa solta, pedido de ajuda sobre o "
    "assistente, assunto fora do cuidado da pessoa idosa, ou mensagem "
    "ambigua demais para decidir.\n\n"
    "Responda apenas com uma palavra: secretario, especialista ou esclarecer."
)

HISTORICO = "Ultimas falas do grupo, da mais antiga para a mais recente:\n{conversa}\n"

PROMPT_CORRIGIR = (
    "Resposta invalida: {erro}\n"
    "Responda apenas com uma palavra: secretario, especialista ou esclarecer."
)

# ---------------------------------------------------------------------------
# Guardrail
# ---------------------------------------------------------------------------


def _normalizar(texto) -> str:
    sem_acento = unicodedata.normalize("NFKD", str(texto))
    sem_acento = sem_acento.encode("ascii", "ignore").decode("ascii")
    return sem_acento.lower()


def validar_rota(saida):
    """(True, rota) se a saida cita exatamente uma rota valida; senao (False, motivo)."""
    palavras = set(re.findall(r"[a-z]+", _normalizar(saida)))
    citadas = [rota for rota in ROTAS if rota in palavras]

    if len(citadas) == 1:
        return (True, citadas[0])

    if not citadas:
        return (False, "nenhuma rota valida na resposta.")

    return (False, "mais de uma rota na resposta: " + ", ".join(citadas) + ".")


# ---------------------------------------------------------------------------
# Agente
# ---------------------------------------------------------------------------


def rota_direta(mensagem, compromisso_em_aberto=False, pendente=False):
    """Rota que dispensa a LLM, ou None. Pergunta sempre vai a LLM."""
    texto = _normalizar(mensagem).strip()

    if CUMPRIMENTO.fullmatch(texto):
        return "esclarecer"

    # Sinal de urgencia: o Especialista abre a resposta com o aviso do SAMU
    if aviso_de_urgencia(texto):
        return "especialista"

    if "?" in texto:
        return None

    # Resposta a pergunta de remarcacao: o Secretario decide pela mesma regex
    if pendente and confirma_remarcacao(texto) is not None:
        return "secretario"

    if compromisso_em_aberto and ASSUME.search(texto):
        return "secretario"

    return None


def roteador(mensagem, historico=None, compromisso_em_aberto=False, pendente=False) -> dict:
    """Devolve {"rota": ...}. Sem rota valida apos as tentativas, `esclarecer`."""
    if not (mensagem or "").strip():
        return {"rota": "esclarecer"}

    direta = rota_direta(mensagem, compromisso_em_aberto, pendente)
    if direta:
        return {"rota": direta}

    falas = (historico or [])[-FALAS_DO_HISTORICO:]

    pedido = PROMPT_ROTEADOR.format(
        mensagem=mensagem.strip(),
        aberto="sim" if compromisso_em_aberto else "nao",
        pendente="sim" if pendente else "nao",
        historico=HISTORICO.format(conversa=formatar(falas)) if falas else "",
    )

    mensagens = [
        {"role": "system", "content": PERSONA},
        {"role": "user", "content": pedido},
    ]

    for _ in range(MAX_TENTATIVAS):
        texto = str(obter_llm().invoke(mensagens).content).strip()

        aprovado, saida = validar_rota(texto)

        if aprovado:
            return {"rota": saida}

        mensagens = mensagens[:2] + [
            {"role": "assistant", "content": texto},
            {"role": "user", "content": PROMPT_CORRIGIR.format(erro=saida)},
        ]

    return {"rota": "esclarecer"}
