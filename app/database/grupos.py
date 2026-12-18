"""SQL da tabela grupos: um registro por grupo do WhatsApp."""

from app.database.banco import ajustar, conectar


def obter_ou_criar(jid: str) -> int:
    """Id do grupo pelo JID; cria na primeira mensagem."""
    with conectar() as conexao:
        conexao.execute(
            ajustar("INSERT INTO grupos (jid) VALUES (?) ON CONFLICT (jid) DO NOTHING"),
            (jid,),
        )
        return conexao.execute(
            ajustar("SELECT id FROM grupos WHERE jid = ?"), (jid,)
        ).fetchone()[0]
