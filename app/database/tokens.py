"""Tokens do Google Calendar, um por cuidador. Unico lugar que fala com `tokens_calendar`."""

import json
from typing import Optional

from google.oauth2.credentials import Credentials

from app.config.configuracoes import SCOPES
from app.database.banco import ajustar, conectar


def carregar(cuidador_id) -> Optional[Credentials]:
    """Credenciais do cuidador, ou None se ele ainda nao conectou a agenda."""
    with conectar() as conexao:
        linha = conexao.execute(
            ajustar("SELECT token FROM tokens_calendar WHERE cuidador_id = ?"),
            (cuidador_id,),
        ).fetchone()

    if not linha:
        return None

    return Credentials.from_authorized_user_info(json.loads(linha[0]), SCOPES)


def salvar(cuidador_id, creds: Credentials) -> None:
    """Grava ou atualiza o token do cuidador."""
    with conectar() as conexao:
        conexao.execute(
            ajustar(
                "INSERT INTO tokens_calendar (cuidador_id, token) VALUES (?, ?) "
                "ON CONFLICT (cuidador_id) DO UPDATE SET "
                "token = EXCLUDED.token, atualizado_em = CURRENT_TIMESTAMP"
            ),
            (cuidador_id, creds.to_json()),
        )


def apagar(cuidador_id) -> None:
    """Remove o token do cuidador; ele volta a receber o link de autorizacao."""
    with conectar() as conexao:
        conexao.execute(
            ajustar("DELETE FROM tokens_calendar WHERE cuidador_id = ?"),
            (cuidador_id,),
        )
