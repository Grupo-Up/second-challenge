"""Indice do Guia do Cuidador: PDF -> trechos -> embeddings locais -> busca."""

import hashlib
import re
from functools import lru_cache
from pathlib import Path

from langchain_community.document_loaders import PyPDFLoader
from langchain_core.documents import Document
from langchain_core.vectorstores import InMemoryVectorStore
from langchain_huggingface import HuggingFaceEmbeddings
from langchain_text_splitters import RecursiveCharacterTextSplitter

from app.config.configuracoes import PASTA_DADOS, PDF_GUIA

# Multilingue e treinado para busca. A familia E5 espera os prefixos
# "query: " (pergunta) e "passage: " (trecho).
EMBED_MODEL = "intfloat/multilingual-e5-base"

CHUNK_SIZE = 1000
CHUNK_OVERLAP = 150
TOP_K = 4
# Trechos menores costumam ser so titulos de secao
MIN_CHARS_TRECHO = 200

# O PDF quebra palavras no fim da linha ("hi-\ngiene"); sem juntar, a busca
# nao acha "higiene"
HIFEN_DE_QUEBRA = re.compile(r"(\w)-[ \t]*\n[ \t]*(\w)")


def carrega_pdf(caminho: Path = PDF_GUIA) -> list[Document]:
    """Lê o PDF e devolve uma lista de documentos (um por página)."""
    if not caminho.exists():
        raise FileNotFoundError(f"PDF não encontrado em: {caminho}")

    paginas = list(PyPDFLoader(str(caminho)).lazy_load())

    for pagina in paginas:
        pagina.page_content = HIFEN_DE_QUEBRA.sub(r"\1\2", pagina.page_content)

    return paginas


def divide_em_trechos(paginas: list[Document]) -> list[Document]:
    """Divide as páginas em trechos menores, preservando os metadados (página)."""
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=CHUNK_SIZE, chunk_overlap=CHUNK_OVERLAP
    )
    trechos = splitter.split_documents(paginas)
    # Descarta trechos vazios ou curtos demais (capas, títulos de seção).
    return [t for t in trechos if len(t.page_content.strip()) >= MIN_CHARS_TRECHO]


def arquivo_do_indice(caminho: Path | None = None) -> Path:
    """JSON do indice salvo. Mudou o PDF, o modelo ou os trechos: muda o nome e o indice e refeito."""
    caminho = caminho or PDF_GUIA
    parametros = f"{EMBED_MODEL}|{CHUNK_SIZE}|{CHUNK_OVERLAP}|{MIN_CHARS_TRECHO}"
    assinatura = hashlib.sha256(caminho.read_bytes() + parametros.encode()).hexdigest()[:12]
    return PASTA_DADOS / f"indice_guia-{assinatura}.json"


@lru_cache(maxsize=1)
def get_vector_store() -> InMemoryVectorStore:
    """Carrega o índice salvo em disco ou monta e salva na primeira vez."""
    embeddings = HuggingFaceEmbeddings(
        model_name=EMBED_MODEL,
        encode_kwargs={"prompt": "passage: ", "normalize_embeddings": True},
        query_encode_kwargs={"prompt": "query: ", "normalize_embeddings": True},
    )

    if not PDF_GUIA.exists():
        raise FileNotFoundError(f"PDF não encontrado em: {PDF_GUIA}")

    arquivo = arquivo_do_indice()

    if arquivo.exists():
        print(f"[RAG] índice carregado de {arquivo.name}.")
        return InMemoryVectorStore.load(str(arquivo), embeddings)

    paginas = carrega_pdf()
    trechos = divide_em_trechos(paginas)
    indice = InMemoryVectorStore.from_documents(trechos, embeddings)

    arquivo.parent.mkdir(parents=True, exist_ok=True)
    indice.dump(str(arquivo))

    print(f"[RAG] {len(paginas)} páginas -> {len(trechos)} trechos indexados e salvos em {arquivo.name}.")
    return indice


def buscar(pergunta: str, k: int = TOP_K) -> list[Document]:
    """Os k trechos do Guia mais proximos da pergunta."""
    return get_vector_store().similarity_search(pergunta, k=k)
