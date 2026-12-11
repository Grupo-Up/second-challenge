"""SQL da tabela compromissos. Unico lugar que le ou escreve nela.

Toda leitura e escrita e filtrada pelo grupo: uma familia nao ve a agenda de outra.
"""

from typing import Any, Optional

from app.database.banco import ajustar, conectar

# Campos devolvidos a tool, com os nomes no lugar dos ids
CAMPOS = (
    "id", "tipo", "pessoa_idosa", "especialidade", "data",
    "horario", "local", "responsavel", "status", "evento_calendar",
)
COLUNAS = CAMPOS + ("grupo_id", "idoso_id", "responsavel_id")

_SELECT = (
    "SELECT c.id, c.tipo, i.nome, c.especialidade, c.data, c.horario, c.local, "
    "r.nome, c.status, c.evento_calendar, c.grupo_id, c.idoso_id, c.responsavel_id "
    "FROM compromissos c "
    "JOIN idosos i ON i.id = c.idoso_id "
    "LEFT JOIN cuidadores r ON r.id = c.responsavel_id"
)


def _resumo(conexao, compromisso_id) -> tuple:
    """Linha devolvida ao agente depois de criar, alterar ou cancelar."""
    return conexao.execute(
        ajustar(
            "SELECT c.id, c.tipo, i.nome, c.data, c.horario, c.status "
            "FROM compromissos c JOIN idosos i ON i.id = c.idoso_id WHERE c.id = ?"
        ),
        (compromisso_id,),
    ).fetchone()


def listar_ativos(grupo_id) -> list[dict]:
    """Compromissos ativos do grupo, ordenados por id."""
    with conectar() as conexao:
        linhas = conexao.execute(
            ajustar(f"{_SELECT} WHERE c.grupo_id = ? AND c.status = 'ativo' ORDER BY c.id"),
            (grupo_id,),
        ).fetchall()

    return [dict(zip(COLUNAS, linha)) for linha in linhas]


def buscar_ativo(grupo_id, compromisso_id) -> Optional[dict]:
    """Um compromisso ativo do grupo pelo id, ou None."""
    with conectar() as conexao:
        linha = conexao.execute(
            ajustar(f"{_SELECT} WHERE c.grupo_id = ? AND c.id = ? AND c.status = 'ativo'"),
            (grupo_id, compromisso_id),
        ).fetchone()

    return dict(zip(COLUNAS, linha)) if linha else None


def consultar(grupo_id, compromisso_id=None, data=None, idoso_id=None, de=None, ate=None) -> list[tuple]:
    """Ativos do grupo que batem com os filtros, em ordem cronologica.

    `de` e `ate` (AAAA-MM-DD): periodo, com os dois dias inclusos.
    """
    filtros = ["c.grupo_id = ?", "c.status = 'ativo'"]
    valores: list[Any] = [grupo_id]

    for coluna, operador, valor in (
        ("c.id", "=", compromisso_id),
        ("c.data", "=", data),
        ("c.idoso_id", "=", idoso_id),
        ("c.data", ">=", de),
        ("c.data", "<=", ate),
    ):
        if valor is not None:
            filtros.append(f"{coluna} {operador} ?")
            valores.append(valor)

    with conectar() as conexao:
        linhas = conexao.execute(
            ajustar(f"{_SELECT} WHERE {' AND '.join(filtros)} ORDER BY c.data, c.horario, c.id"),
            valores,
        ).fetchall()

    return [linha[: len(CAMPOS)] for linha in linhas]


def inserir_se_novo(
    grupo_id, idoso_id, responsavel_id, tipo, especialidade, data, horario, local
) -> tuple[Optional[tuple], Optional[tuple]]:
    """Insere, a menos que ja exista ativo igual no grupo (tipo, idoso, data, horario).

    Devolve (existente, criado): `existente` e (id, evento_calendar) do
    duplicado; `criado` e a linha de resumo do novo. Busca e insert na mesma
    transacao.
    """
    with conectar() as conexao:
        existente = conexao.execute(
            ajustar(
                "SELECT id, evento_calendar FROM compromissos "
                "WHERE grupo_id = ? AND status = 'ativo' AND tipo = ? AND idoso_id = ? "
                "AND data = ? AND horario = ? LIMIT 1"
            ),
            (grupo_id, tipo, idoso_id, data, horario),
        ).fetchone()

        if existente:
            return existente, None

        novo_id = conexao.execute(
            ajustar(
                "INSERT INTO compromissos "
                "(grupo_id, idoso_id, responsavel_id, tipo, especialidade, data, horario, local) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?) RETURNING id"
            ),
            (grupo_id, idoso_id, responsavel_id, tipo, especialidade, data, horario, local),
        ).fetchone()[0]

        return None, _resumo(conexao, novo_id)


def alterar(
    grupo_id, compromisso_id, idoso_id, responsavel_id, tipo, especialidade, data, horario, local
) -> Optional[tuple]:
    """Atualiza um ativo do grupo. Devolve o resumo ou None se nao achou."""
    with conectar() as conexao:
        alterado = conexao.execute(
            ajustar(
                "UPDATE compromissos SET idoso_id = ?, responsavel_id = ?, tipo = ?, "
                "especialidade = ?, data = ?, horario = ?, local = ?, "
                "atualizado_em = CURRENT_TIMESTAMP "
                "WHERE id = ? AND grupo_id = ? AND status = 'ativo' RETURNING id"
            ),
            (idoso_id, responsavel_id, tipo, especialidade, data, horario, local,
             compromisso_id, grupo_id),
        ).fetchone()

        return _resumo(conexao, compromisso_id) if alterado else None


def cancelar(compromisso_id, grupo_id=None) -> Optional[tuple]:
    """Marca como cancelado, sem apagar a linha. Devolve o resumo ou None.

    Sem `grupo_id` so na sincronizacao do Google, que ja vem filtrada pelo cuidador.
    """
    filtro, valores = ("AND grupo_id = ?", (compromisso_id, grupo_id)) if grupo_id else ("", (compromisso_id,))

    with conectar() as conexao:
        cancelado = conexao.execute(
            ajustar(
                "UPDATE compromissos SET status = 'cancelado', "
                "atualizado_em = CURRENT_TIMESTAMP "
                f"WHERE id = ? {filtro} AND status = 'ativo' RETURNING id"
            ),
            valores,
        ).fetchone()

        return _resumo(conexao, compromisso_id) if cancelado else None


def gravar_evento_calendar(compromisso_id, evento_id) -> None:
    """Guarda (ou limpa, com None) o id do evento no Google Calendar."""
    with conectar() as conexao:
        conexao.execute(
            ajustar(
                "UPDATE compromissos SET evento_calendar = ?, "
                "atualizado_em = CURRENT_TIMESTAMP WHERE id = ?"
            ),
            (evento_id, compromisso_id),
        )


def pendentes_no_calendar(responsavel_id) -> list[dict]:
    """Ativos do cuidador ainda sem evento no Google Calendar, de qualquer grupo."""
    with conectar() as conexao:
        linhas = conexao.execute(
            ajustar(
                f"{_SELECT} WHERE c.responsavel_id = ? AND c.status = 'ativo' "
                "AND c.evento_calendar IS NULL ORDER BY c.id"
            ),
            (responsavel_id,),
        ).fetchall()

    return [dict(zip(COLUNAS, linha)) for linha in linhas]
