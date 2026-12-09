"""SQL da tabela idosos: as pessoas idosas que cada grupo acompanha."""

from app.database.banco import ajustar, conectar


def listar_do_grupo(grupo_id) -> list[dict]:
    """Idosos do grupo, em ordem de cadastro."""
    with conectar() as conexao:
        linhas = conexao.execute(
            ajustar("SELECT id, nome FROM idosos WHERE grupo_id = ? ORDER BY id"),
            (grupo_id,),
        ).fetchall()

    return [{"id": linha[0], "nome": linha[1]} for linha in linhas]


def criar(grupo_id, nome: str) -> int:
    with conectar() as conexao:
        return conexao.execute(
            ajustar("INSERT INTO idosos (grupo_id, nome) VALUES (?, ?) RETURNING id"),
            (grupo_id, nome),
        ).fetchone()[0]
