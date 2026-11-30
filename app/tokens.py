
"""Tokens do Google Calendar, um por responsavel.

Cada responsavel que conectou a propria agenda tem uma linha em
`tokens_calendar` (criada em `app/tools/banco.py`). A chave e o SLUG do
nome dele - minusculo, sem acento, sem espaco. Assim "Maysa Araujo",
"maysa araujo" e "Maysa  ARAUJO" caem no mesmo registro.

Este modulo e o unico lugar que fala com essa tabela.
"""

import json
import re
import unicodedata
from typing import Optional

from google.oauth2.credentials import Credentials

from app.tools.banco import ajustar, conectar

# O mesmo scope usado em `calendario.py`. Mantido em um lugar so para nao
# divergir.
SCOPES = ["https://www.googleapis.com/auth/calendar.events"]


def slug(responsavel: str) -> str:
    """Normaliza o nome para a chave da tabela.

    "Maysa Araujo" -> "maysa_araujo".
    """
    # Remove acentos (NFKD separa a letra do acento; descarta o acento).
    sem_acento = unicodedata.normalize("NFKD", responsavel)
    sem_acento = sem_acento.encode("ascii", "ignore").decode("ascii")

    # Tudo que nao e letra ou numero vira underscore. Minusculo no fim.
    limpo = re.sub(r"[^a-zA-Z0-9]+", "_", sem_acento).strip("_").lower()

    return limpo


def carregar(responsavel: str) -> Optional[Credentials]:
    """Devolve as credenciais do responsavel, ou None se ele nao conectou."""
    chave = slug(responsavel)

    with conectar() as conexao:
        linha = conexao.execute(
            ajustar("SELECT token FROM tokens_calendar WHERE responsavel = ?"),
            (chave,),
        ).fetchone()

    if not linha:
        return None

    return Credentials.from_authorized_user_info(json.loads(linha[0]), SCOPES)


def salvar(responsavel: str, creds: Credentials) -> None:
    """Grava (ou atualiza) o token do responsavel.

    `responsavel` aqui e o nome CRU vindo da OAuth (ex: "Jose Felipe"). Ele
    vira o `nome_canonico` da pessoa: todos os compromissos com slug igual
    sao padronizados para esse nome.
    """
    chave = slug(responsavel)
    token = creds.to_json()

    with conectar() as conexao:
        # UPSERT: cria se nao existe, atualiza se ja existe.
        conexao.execute(
            ajustar(
                "INSERT INTO tokens_calendar (responsavel, token, nome_canonico) "
                "VALUES (?, ?, ?) "
                "ON CONFLICT (responsavel) DO UPDATE SET "
                "token = EXCLUDED.token, "
                "nome_canonico = EXCLUDED.nome_canonico, "
                "atualizado_em = CURRENT_TIMESTAMP"
            ),
            (chave, token, responsavel),
        )

        # Padroniza compromissos existentes cujo slug bate com o novo
        # canonico. Resolve o caso "token era 'jose', compromisso era 'Jose
        # Felipe'": depois da autorizacao, tudo vira o canonico.
        linhas = conexao.execute(
            "SELECT id, responsavel FROM compromissos WHERE status = 'ativo'"
        ).fetchall()

        for comp_id, atual in linhas:
            if atual and slug(atual) == chave and atual != responsavel:
                conexao.execute(
                    ajustar(
                        "UPDATE compromissos SET responsavel = ?, "
                        "atualizado_em = CURRENT_TIMESTAMP WHERE id = ?"
                    ),
                    (responsavel, comp_id),
                )


def canonicalizar(nome: str) -> str:
    """Devolve o nome canonico salvo em tokens_calendar para esse slug.

    Se ainda nao ha token para essa pessoa, devolve o `nome` recebido sem
    alterar. Assim e seguro aplicar na entrada da tool mesmo antes da
    primeira autorizacao.
    """
    if not nome:
        return nome

    chave = slug(nome)

    with conectar() as conexao:
        linha = conexao.execute(
            ajustar(
                "SELECT nome_canonico FROM tokens_calendar "
                "WHERE responsavel = ?"
            ),
            (chave,),
        ).fetchone()

    if linha and linha[0]:
        return linha[0]

    return nome
