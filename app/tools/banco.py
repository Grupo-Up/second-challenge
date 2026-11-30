
"""Onde os compromissos sao gravados.

Dois bancos, escolhidos pela DATABASE_URL:

    postgresql://...  ->  psycopg, o container do compose.yml
    nao definida      ->  SQLite em dados/agenda.sqlite

O time usa os dois: quem roda o Docker nao troca de banco, quem nao roda
nao instala nada. Este e o unico arquivo que sabe que ha dois.
"""

import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

ARQUIVO = Path(__file__).resolve().parents[2] / "dados" / "agenda.sqlite"

SCHEMA_POSTGRES = """
CREATE TABLE IF NOT EXISTS compromissos (
    id BIGSERIAL PRIMARY KEY,
    tipo TEXT NOT NULL,
    pessoa_idosa TEXT NOT NULL,
    especialidade TEXT,
    data DATE NOT NULL,
    horario TIME NOT NULL,
    local TEXT,
    responsavel TEXT,
    status TEXT NOT NULL DEFAULT 'ativo'
        CHECK (status IN ('ativo', 'cancelado')),
    evento_calendar TEXT,
    criado_em TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    atualizado_em TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- Um token do Google Calendar por responsavel. A chave e o slug do nome.
-- `nome_canonico` guarda a forma "oficial" do nome (como veio na OAuth)
-- para padronizar todos os compromissos dessa pessoa.
CREATE TABLE IF NOT EXISTS tokens_calendar (
    responsavel TEXT PRIMARY KEY,
    token TEXT NOT NULL,
    nome_canonico TEXT,
    criado_em TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    atualizado_em TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""

# O SQLite nao tem DATE nem TIME, guarda texto. Como o projeto ja usa
# AAAA-MM-DD e HH:MM, ordenar como texto da a ordem cronologica.
SCHEMA_SQLITE = """
CREATE TABLE IF NOT EXISTS compromissos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tipo TEXT NOT NULL,
    pessoa_idosa TEXT NOT NULL,
    especialidade TEXT,
    data TEXT NOT NULL,
    horario TEXT NOT NULL,
    local TEXT,
    responsavel TEXT,
    status TEXT NOT NULL DEFAULT 'ativo'
        CHECK (status IN ('ativo', 'cancelado')),
    evento_calendar TEXT,
    criado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    atualizado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- Um token do Google Calendar por responsavel. A chave e o slug do nome.
-- `nome_canonico` guarda a forma "oficial" do nome (como veio na OAuth)
-- para padronizar todos os compromissos dessa pessoa.
CREATE TABLE IF NOT EXISTS tokens_calendar (
    responsavel TEXT PRIMARY KEY,
    token TEXT NOT NULL,
    nome_canonico TEXT,
    criado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    atualizado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


def usa_postgres() -> bool:
    """Lido a cada chamada, nao na importacao: assim da para trocar de
    banco num teste sem reimportar o modulo."""
    return (os.environ.get("DATABASE_URL") or "").startswith("postgresql")


def ajustar(sql: str) -> str:
    """O SQL e escrito com `?`; o psycopg usa `%s`."""
    return sql.replace("?", "%s") if usa_postgres() else sql


@contextmanager
def conectar():
    """Abre a conexao, cria a tabela se faltar, commita e fecha.

    Desfaz tudo se houver excecao: a tool nunca deve deixar meia escrita.
    """
    if usa_postgres():
        import psycopg

        conexao = psycopg.connect(os.environ["DATABASE_URL"])
        esquema = SCHEMA_POSTGRES
    else:
        ARQUIVO.parent.mkdir(parents=True, exist_ok=True)
        # timeout=30: se outro writer estiver com o lock (outra request,
        # DB Browser), espera ate 30s em vez de falhar apos os 5s default.
        conexao = sqlite3.connect(str(ARQUIVO), timeout=30)
        # WAL: leituras e escritas rodam concorrentes (um writer por vez,
        # leitores nunca bloqueiam). Persiste no arquivo; precisa rodar
        # so uma vez por banco, mas repetir e barato.
        conexao.execute("PRAGMA journal_mode=WAL")
        # Redundante com o timeout acima, mas explicito.
        conexao.execute("PRAGMA busy_timeout = 30000")
        esquema = SCHEMA_SQLITE

    try:
        # Cada CREATE TABLE do schema roda em uma chamada separada: tanto o
        # SQLite quanto o psycopg aceitam so uma statement por execute().
        for comando in filter(None, (c.strip() for c in esquema.split(";"))):
            conexao.execute(comando)

        # Migracoes idempotentes: adicionam colunas em bancos criados antes
        # de elas existirem no schema. SQLite e Postgres levantam erro se
        # ja existem; nesse caso a tentativa e ignorada.
        for ddl in (
            "ALTER TABLE compromissos ADD COLUMN evento_calendar TEXT",
            "ALTER TABLE tokens_calendar ADD COLUMN nome_canonico TEXT",
        ):
            try:
                conexao.execute(ddl)
            except Exception:
                conexao.rollback()
        yield conexao
        conexao.commit()
    except Exception:
        conexao.rollback()
        raise
    finally:
        conexao.close()
