"""Conexao com o banco da agenda e o schema.

Dois bancos, escolhidos pela DATABASE_URL:

    postgresql://...  ->  psycopg, o container do compose.yml
    nao definida      ->  SQLite em dados/agenda.sqlite

Este e o unico arquivo que sabe que ha dois. Modelo em docs/banco.dbml.
"""

import os
import sqlite3
from contextlib import contextmanager

from app.config.configuracoes import ARQUIVO_AGENDA

# Variavel do modulo: os testes apontam para um arquivo temporario
ARQUIVO = ARQUIVO_AGENDA

SCHEMA_POSTGRES = """
CREATE TABLE IF NOT EXISTS grupos (
    id BIGSERIAL PRIMARY KEY,
    jid TEXT NOT NULL UNIQUE,
    criado_em TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS cuidadores (
    id BIGSERIAL PRIMARY KEY,
    whatsapp_id TEXT NOT NULL UNIQUE,
    nome TEXT,
    criado_em TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS idosos (
    id BIGSERIAL PRIMARY KEY,
    grupo_id BIGINT NOT NULL REFERENCES grupos(id),
    nome TEXT NOT NULL,
    whatsapp_id TEXT,
    observacoes TEXT,
    criado_em TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    atualizado_em TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS tokens_calendar (
    cuidador_id BIGINT PRIMARY KEY REFERENCES cuidadores(id),
    token TEXT NOT NULL,
    criado_em TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    atualizado_em TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS compromissos (
    id BIGSERIAL PRIMARY KEY,
    grupo_id BIGINT NOT NULL REFERENCES grupos(id),
    idoso_id BIGINT NOT NULL REFERENCES idosos(id),
    responsavel_id BIGINT REFERENCES cuidadores(id),
    tipo TEXT NOT NULL,
    especialidade TEXT,
    data DATE NOT NULL,
    horario TIME NOT NULL,
    local TEXT,
    status TEXT NOT NULL DEFAULT 'ativo'
        CHECK (status IN ('ativo', 'cancelado')),
    evento_calendar TEXT,
    criado_em TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    atualizado_em TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
)
"""

# SQLite nao tem DATE nem TIME: guarda texto. AAAA-MM-DD e HH:MM ordenam certo como texto.
SCHEMA_SQLITE = """
CREATE TABLE IF NOT EXISTS grupos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    jid TEXT NOT NULL UNIQUE,
    criado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS cuidadores (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    whatsapp_id TEXT NOT NULL UNIQUE,
    nome TEXT,
    criado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS idosos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    grupo_id INTEGER NOT NULL REFERENCES grupos(id),
    nome TEXT NOT NULL,
    whatsapp_id TEXT,
    observacoes TEXT,
    criado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    atualizado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS tokens_calendar (
    cuidador_id INTEGER PRIMARY KEY REFERENCES cuidadores(id),
    token TEXT NOT NULL,
    criado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    atualizado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS compromissos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    grupo_id INTEGER NOT NULL REFERENCES grupos(id),
    idoso_id INTEGER NOT NULL REFERENCES idosos(id),
    responsavel_id INTEGER REFERENCES cuidadores(id),
    tipo TEXT NOT NULL,
    especialidade TEXT,
    data TEXT NOT NULL,
    horario TEXT NOT NULL,
    local TEXT,
    status TEXT NOT NULL DEFAULT 'ativo'
        CHECK (status IN ('ativo', 'cancelado')),
    evento_calendar TEXT,
    criado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    atualizado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
)
"""


def usa_postgres() -> bool:
    """Lido a cada chamada: da para trocar de banco num teste sem reimportar."""
    return (os.environ.get("DATABASE_URL") or "").startswith("postgresql")


def ajustar(sql: str) -> str:
    """O SQL e escrito com `?`; o psycopg usa `%s`."""
    return sql.replace("?", "%s") if usa_postgres() else sql


def _colunas(conexao, tabela) -> set[str]:
    if usa_postgres():
        linhas = conexao.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = %s",
            (tabela,),
        ).fetchall()
        return {linha[0] for linha in linhas}

    return {linha[1] for linha in conexao.execute(f"PRAGMA table_info({tabela})").fetchall()}


def _guardar_formato_antigo(conexao) -> None:
    """Banco do modelo anterior (nome em texto): renomeia para *_legado, sem apagar nada."""
    if "pessoa_idosa" not in _colunas(conexao, "compromissos"):
        return

    conexao.execute("ALTER TABLE compromissos RENAME TO compromissos_legado")

    if "nome_canonico" in _colunas(conexao, "tokens_calendar"):
        conexao.execute("ALTER TABLE tokens_calendar RENAME TO tokens_calendar_legado")

    print("banco: tabelas do modelo anterior renomeadas para *_legado", flush=True)


@contextmanager
def conectar():
    """Abre a conexao, cria as tabelas se faltarem, commita e fecha.

    Desfaz tudo se houver excecao: nunca fica meia escrita.
    """
    if usa_postgres():
        import psycopg

        conexao = psycopg.connect(os.environ["DATABASE_URL"])
        esquema = SCHEMA_POSTGRES
    else:
        ARQUIVO.parent.mkdir(parents=True, exist_ok=True)
        # timeout=30: espera outro writer (outra request, DB Browser) em vez de falhar
        conexao = sqlite3.connect(str(ARQUIVO), timeout=30)
        # WAL: leitores nao bloqueiam a escrita
        conexao.execute("PRAGMA journal_mode=WAL")
        conexao.execute("PRAGMA busy_timeout = 30000")
        # SQLite so confere chave estrangeira com isto ligado, por conexao
        conexao.execute("PRAGMA foreign_keys = ON")
        esquema = SCHEMA_SQLITE

    try:
        _guardar_formato_antigo(conexao)

        # Um comando por execute(): SQLite e psycopg aceitam so um por vez
        for comando in filter(None, (c.strip() for c in esquema.split(";"))):
            conexao.execute(comando)

        yield conexao
        conexao.commit()
    except Exception:
        conexao.rollback()
        raise
    finally:
        conexao.close()
