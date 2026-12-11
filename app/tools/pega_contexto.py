"""Tool de busca no Guia do Cuidador."""

from langchain_core.tools import tool

from app.rag import RAG


def pagina(doc) -> int:
    # Metadado comeca em 0; a pagina mostrada, em 1
    return doc.metadata.get("page", 0) + 1


def formatar_trechos(docs) -> str:
    return "\n\n---\n\n".join(f"[Página {pagina(d)}]\n{d.page_content}" for d in docs)


@tool
def pega_contexto(query: str) -> str:
    """Busca trechos relevantes do Guia do Cuidador para responder a uma pergunta
    sobre cuidados com a pessoa idosa. Retorna os trechos com o número da página."""
    docs = RAG.buscar(query)
    if not docs:
        return "Nenhum trecho relevante encontrado na base de conhecimento."
    return formatar_trechos(docs)
