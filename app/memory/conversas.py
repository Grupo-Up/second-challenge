"""Checkpointer do LangGraph: guarda o estado de cada grupo entre mensagens.

Com DATABASE_URL de Postgres, o estado vai para o banco; sem ela, SQLite local.
"""

import os
import sqlite3
from functools import lru_cache

from langgraph.checkpoint.base import BaseCheckpointSaver

from app.config.configuracoes import ARQUIVO_CONVERSAS
from app.database.banco import usa_postgres


def _memoria_postgres() -> BaseCheckpointSaver:
    from langgraph.checkpoint.postgres import PostgresSaver
    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool

    pool = ConnectionPool(
        os.environ["DATABASE_URL"],
        max_size=10,
        open=True,
        # prepare_threshold=0: o pooler do Neon nao aceita prepared statements
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
        # O Neon derruba conexao ociosa: testa antes de entregar
        check=ConnectionPool.check_connection,
    )
    memoria = PostgresSaver(pool)
    memoria.setup()
    return memoria


def _memoria_sqlite() -> BaseCheckpointSaver:
    from langgraph.checkpoint.sqlite import SqliteSaver

    ARQUIVO_CONVERSAS.parent.mkdir(parents=True, exist_ok=True)

    # check_same_thread=False: o uvicorn atende pedidos em threads diferentes
    conexao = sqlite3.connect(str(ARQUIVO_CONVERSAS), check_same_thread=False)

    return SqliteSaver(conexao)


@lru_cache(maxsize=1)
def obter_memoria() -> BaseCheckpointSaver:
    """Um checkpointer para o processo todo, aberto na primeira chamada."""
    return _memoria_postgres() if usa_postgres() else _memoria_sqlite()


def apagar_thread(thread: str) -> None:
    """Apaga o estado salvo de um grupo."""
    obter_memoria().delete_thread(thread)
