"""Ultimas falas do grupo, usadas como contexto pelos agentes."""

# Umas seis trocas: o bastante para resolver "ela" e "essa consulta" sem
# guardar a conversa inteira
MAX_HISTORICO = 12


def acrescentar(historico, mensagem, autor=None, resposta=None) -> list[dict]:
    """Adiciona a mensagem e a resposta do assistente e corta nas ultimas falas."""
    falas = list(historico or [])

    mensagem = (mensagem or "").strip()
    resposta = (resposta or "").strip()

    if mensagem:
        falas.append({"quem": autor or "alguem do grupo", "texto": mensagem})

    # A resposta entra para o agente saber que "sim, foi" responde a ele
    if resposta:
        falas.append({"quem": "assistente", "texto": resposta})

    return falas[-MAX_HISTORICO:]


def formatar(historico) -> str:
    """Uma fala por linha, no formato "quem: texto"."""
    return "\n".join(f"{f['quem']}: {f['texto']}" for f in historico or [])
