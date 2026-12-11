"""O estado que atravessa o grafo. Nenhum no guarda dado fora dele."""

from typing import Optional

from typing_extensions import TypedDict


class EstadoGrupo(TypedDict, total=False):
    """Tudo que o grafo le e escreve durante uma mensagem do grupo."""

    # --- entrada ---
    mensagem: str
    # Base para resolver "amanha" e "quinta-feira"
    data_mensagem: str
    # Base para resolver "eu levo ela"
    autor: Optional[str]
    # Id do WhatsApp de quem escreveu: identifica o cuidador
    autor_id: Optional[str]
    # Registro do grupo no banco: filtra toda leitura e escrita da agenda
    grupo_id: int

    # --- decisao do Roteador: secretario, especialista ou esclarecer ---
    rota: Optional[str]

    # --- compromissos em aberto (persistem entre mensagens, um thread por grupo) ---
    # Um por cuidador, pela chave de quem anunciou: {"compromisso", "pendente", "atualizado"}.
    # "pendente": dados que contradisseram o combinado, a espera de confirmacao
    abertos: dict[str, dict]

    # --- compromisso que esta mensagem tocou ---
    compromisso: Optional[dict]
    pendente: Optional[dict]
    # Gravou nesta mensagem
    encerrado: bool

    # --- memoria curta: ultimas falas do grupo e do assistente ---
    historico: list[dict]

    # --- saida ---
    # Ultimo retorno da tool de agenda nesta mensagem, para o log
    gravacao: Optional[str]
    # Compromisso criado nesta mensagem: dispara a busca de preparos
    recem_gravado: Optional[dict]
    resposta: Optional[str]
