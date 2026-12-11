"""Cliente LLM do Groq, o mesmo para todos os agentes."""

from functools import lru_cache

from app.config.configuracoes import GROQ_MODEL, GROQ_REASONING_EFFORT


@lru_cache(maxsize=1)
def obter_llm():
    """Criado na primeira chamada: importar o projeto nao exige chave de API."""
    from langchain_groq import ChatGroq

    # gpt-oss-20b raciocina antes de responder: limite curto deixa a resposta
    # vazia, e sem reasoning_format="hidden" o raciocinio vaza no conteudo.
    return ChatGroq(
        model=GROQ_MODEL,
        temperature=0.3,
        max_tokens=2000,
        reasoning_format="hidden",
        reasoning_effort=GROQ_REASONING_EFFORT,
    )
