"""Checkpointer do LangGraph: guarda o estado de cada grupo entre mensagens."""

import sqlite3
from functools import lru_cache

from langgraph.checkpoint.sqlite import SqliteSaver

from app.config.configuracoes import ARQUIVO_CONVERSAS


@lru_cache(maxsize=1)
def obter_memoria() -> SqliteSaver:
    """Uma conexao para o processo todo, aberta na primeira chamada."""
    ARQUIVO_CONVERSAS.parent.mkdir(parents=True, exist_ok=True)

    # check_same_thread=False: o uvicorn atende pedidos em threads diferentes
    conexao = sqlite3.connect(str(ARQUIVO_CONVERSAS), check_same_thread=False)

    return SqliteSaver(conexao)


def apagar_thread(thread: str) -> None:
    """Apaga o estado salvo de um grupo."""
    obter_memoria().delete_thread(thread)
