"""SQL da tabela cuidadores: quem participa do grupo e pode acompanhar a pessoa idosa."""

from typing import Optional

from app.database.banco import ajustar, conectar


def obter_ou_criar(whatsapp_id: str, nome: Optional[str] = None) -> int:
    """Id do cuidador pelo id do WhatsApp; cria na primeira vez e atualiza o nome."""
    with conectar() as conexao:
        conexao.execute(
            ajustar(
                "INSERT INTO cuidadores (whatsapp_id, nome) VALUES (?, ?) "
                "ON CONFLICT (whatsapp_id) DO NOTHING"
            ),
            (whatsapp_id, nome),
        )

        # Nome de exibicao pode mudar no WhatsApp: guarda o mais recente
        if nome:
            conexao.execute(
                ajustar("UPDATE cuidadores SET nome = ? WHERE whatsapp_id = ?"),
                (nome, whatsapp_id),
            )

        return conexao.execute(
            ajustar("SELECT id FROM cuidadores WHERE whatsapp_id = ?"), (whatsapp_id,)
        ).fetchone()[0]


def buscar(cuidador_id) -> Optional[dict]:
    with conectar() as conexao:
        linha = conexao.execute(
            ajustar("SELECT id, whatsapp_id, nome FROM cuidadores WHERE id = ?"),
            (cuidador_id,),
        ).fetchone()

    return dict(zip(("id", "whatsapp_id", "nome"), linha)) if linha else None
