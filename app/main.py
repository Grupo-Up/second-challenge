
"""Inicializacao da API.

Sobe com:
    python -m uvicorn app.main:app --reload --port 8000

O comando roda a partir da raiz do projeto: e de la que o .env e
encontrado e que o pacote app fica importavel.
"""

import os
import sys
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.rag import RAG
from app.routes import agente, oauth

# O console do Windows usa cp1252 e quebra nos caracteres tipograficos
# que a LLM costuma devolver
sys.stdout.reconfigure(encoding="utf-8", errors="replace")


@asynccontextmanager
async def ciclo_de_vida(_app: FastAPI):
    """Monta o indice do Guia antes de a API atender o primeiro pedido.

    Deixar para a primeira pergunta faria alguem do grupo esperar minutos
    sem resposta. Falhar aqui nao derruba a API: sem o Guia, so a busca no
    Guia para de funcionar.

    PULAR_GUIA=1: sobe rapido; o indice e montado na primeira busca no Guia.
    """
    if os.environ.get("PULAR_GUIA") == "1":
        print("Guia do Cuidador: indice adiado (PULAR_GUIA=1)", flush=True)
    else:
        try:
            RAG.get_vector_store()
        except Exception as erro:
            print("falha ao montar o Guia do Cuidador:", type(erro).__name__, flush=True)

    yield


app = FastAPI(
    title="Agentes de apoio aos cuidados de idosos",
    lifespan=ciclo_de_vida,
)

app.include_router(agente.router)
app.include_router(oauth.router)