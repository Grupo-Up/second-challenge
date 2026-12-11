"""Indice do Guia do Cuidador: PDF -> trechos -> embeddings locais -> busca.

Com DATABASE_URL de Postgres, os trechos ficam na tabela trechos_guia (pgvector)
e a busca e feita no banco. Sem ela, o indice fica em JSON em dados/.

    python -m app.rag.RAG   # sobe os trechos sem subir a API
"""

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
from app.database import banco

# Multilingue e treinado para busca. A familia E5 espera os prefixos
# "query: " (pergunta) e "passage: " (trecho).
EMBED_MODEL = "intfloat/multilingual-e5-base"
# Tamanho do vetor do EMBED_MODEL; trocou o modelo, confira
DIMENSAO = 768

CHUNK_SIZE = 1000
CHUNK_OVERLAP = 150
TOP_K = 4
# Trechos menores costumam ser so titulos de secao
MIN_CHARS_TRECHO = 200

# O PDF quebra palavras no fim da linha ("hi-\ngiene"); sem juntar, a busca
# nao acha "higiene"
HIFEN_DE_QUEBRA = re.compile(r"(\w)-[ \t]*\n[ \t]*(\w)")

# assinatura: versao do indice (PDF + parametros); pagina comeca em 0, como no PyPDFLoader
SCHEMA_TRECHOS = f"""
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS trechos_guia (
    id BIGSERIAL PRIMARY KEY,
    assinatura TEXT NOT NULL,
    pagina INTEGER NOT NULL,
    texto TEXT NOT NULL,
    embedding vector({DIMENSAO}) NOT NULL
)
"""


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


@lru_cache(maxsize=4)
def assinatura_do_indice(caminho: Path = PDF_GUIA) -> str:
    """Mudou o PDF, o modelo ou os trechos: muda a assinatura e o indice e refeito."""
    parametros = f"{EMBED_MODEL}|{CHUNK_SIZE}|{CHUNK_OVERLAP}|{MIN_CHARS_TRECHO}"
    return hashlib.sha256(caminho.read_bytes() + parametros.encode()).hexdigest()[:12]


def arquivo_do_indice(caminho: Path | None = None) -> Path:
    """JSON do indice salvo."""
    return PASTA_DADOS / f"indice_guia-{assinatura_do_indice(caminho or PDF_GUIA)}.json"


@lru_cache(maxsize=1)
def _embeddings() -> HuggingFaceEmbeddings:
    return HuggingFaceEmbeddings(
        model_name=EMBED_MODEL,
        encode_kwargs={"prompt": "passage: ", "normalize_embeddings": True},
        query_encode_kwargs={"prompt": "query: ", "normalize_embeddings": True},
    )


@lru_cache(maxsize=1)
def get_vector_store() -> InMemoryVectorStore:
    """Carrega o índice salvo em disco ou monta e salva na primeira vez."""
    if not PDF_GUIA.exists():
        raise FileNotFoundError(f"PDF não encontrado em: {PDF_GUIA}")

    arquivo = arquivo_do_indice()

    if arquivo.exists():
        print(f"[RAG] índice carregado de {arquivo.name}.")
        return InMemoryVectorStore.load(str(arquivo), _embeddings())

    paginas = carrega_pdf()
    trechos = divide_em_trechos(paginas)
    indice = InMemoryVectorStore.from_documents(trechos, _embeddings())

    arquivo.parent.mkdir(parents=True, exist_ok=True)
    indice.dump(str(arquivo))

    print(f"[RAG] {len(paginas)} páginas -> {len(trechos)} trechos indexados e salvos em {arquivo.name}.")
    return indice


def _vetor(valores) -> str:
    """O pgvector recebe o vetor como texto: '[x,y,...]'."""
    return "[" + ",".join(map(str, valores)) + "]"


def subir_para_postgres() -> None:
    """Grava os trechos do indice local em trechos_guia. Versao atual ja no banco: nao faz nada."""
    assinatura = assinatura_do_indice()

    with banco.conectar() as conexao:
        for comando in filter(None, (c.strip() for c in SCHEMA_TRECHOS.split(";"))):
            conexao.execute(comando)

        ja_subiu = conexao.execute(
            "SELECT 1 FROM trechos_guia WHERE assinatura = %s LIMIT 1", (assinatura,)
        ).fetchone()

    if ja_subiu:
        print(f"[RAG] trechos do índice {assinatura} já estão no banco.")
        return

    # Fora da conexao: montar o indice do zero leva minutos
    linhas = [
        (assinatura, trecho["metadata"].get("page", 0), trecho["text"], _vetor(trecho["vector"]))
        for trecho in get_vector_store().store.values()
    ]

    with banco.conectar() as conexao:
        # Versao antiga sai na mesma transacao: a busca nunca ve duas
        conexao.execute("DELETE FROM trechos_guia WHERE assinatura <> %s", (assinatura,))
        with conexao.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO trechos_guia (assinatura, pagina, texto, embedding)"
                " VALUES (%s, %s, %s, %s::vector)",
                linhas,
            )

    print(f"[RAG] {len(linhas)} trechos gravados no banco (índice {assinatura}).")


@lru_cache(maxsize=1)
def preparar() -> None:
    """Deixa a busca pronta. Postgres: sobe os trechos que faltarem; senao, carrega o JSON."""
    if banco.usa_postgres():
        subir_para_postgres()
        _embeddings()
    else:
        get_vector_store()


def buscar(pergunta: str, k: int = TOP_K) -> list[Document]:
    """Os k trechos do Guia mais proximos da pergunta."""
    preparar()

    if not banco.usa_postgres():
        return get_vector_store().similarity_search(pergunta, k=k)

    # So o vetor da pergunta vai ao banco; o texto fica na maquina
    vetor = _vetor(_embeddings().embed_query(pergunta))

    with banco.conectar() as conexao:
        linhas = conexao.execute(
            "SELECT texto, pagina FROM trechos_guia WHERE assinatura = %s"
            " ORDER BY embedding <=> %s::vector LIMIT %s",
            (assinatura_do_indice(), vetor, k),
        ).fetchall()

    return [Document(page_content=texto, metadata={"page": pagina}) for texto, pagina in linhas]


if __name__ == "__main__":
    preparar()
