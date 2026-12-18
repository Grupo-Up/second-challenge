"""Tool de leitura da agenda do grupo. Nao escreve nada."""

from typing import Optional

from langchain_core.tools import tool

from app.database import compromissos, idosos
from app.schemas.compromisso import hoje
from app.tools.agenda import idosos_com_nome, validar_data_horario

NENHUM = "Nenhum compromisso ativo encontrado."


def _nome_nao_identificado(grupo_id, casados) -> str:
    """O nome nao aponta um idoso so: devolve os cadastrados para a LLM buscar de novo ou perguntar."""
    if casados:
        nomes = ", ".join(i["nome"] for i in casados)
        return f"Mais de uma pessoa idosa do grupo tem esse nome: {nomes}. Pergunte ao grupo de qual se trata."

    cadastrados = idosos.listar_do_grupo(grupo_id)

    if not cadastrados:
        return NENHUM

    nomes = ", ".join(i["nome"] for i in cadastrados)
    return (
        f"Nenhuma pessoa idosa do grupo tem esse nome. Cadastradas: {nomes}. "
        "Consulte com um desses nomes ou sem o filtro pessoa_idosa."
    )


def criar_consulta(grupo_id):
    """A tool `consultar_agenda` presa ao grupo da mensagem: uma familia nao ve a agenda de outra."""

    @tool
    def consultar_agenda(
        compromisso_id: Optional[int] = None,
        data: Optional[str] = None,
        de: Optional[str] = None,
        ate: Optional[str] = None,
        pessoa_idosa: Optional[str] = None,
    ) -> str:
        """Lista os compromissos de cuidado ja gravados na agenda deste grupo.

        Filtros opcionais: compromisso_id, pessoa_idosa e, em AAAA-MM-DD, data
        (um dia) ou de/ate (periodo, dias inclusos; ex.: o mes inteiro).
        Sem data, periodo nem id, lista de hoje em diante.
        """
        try:
            for valor in (data, de, ate):
                validar_data_horario(valor, None, permitir_passada=True)

            if data and (de or ate):
                raise ValueError("use data para um dia ou de/ate para um periodo, nao os dois")

            if de and ate and de > ate:
                raise ValueError("de deve ser igual ou anterior a ate")

            # Sem filtro de data nem id: o que ja passou nao entra, senao "quando e a consulta?" acha a do mes passado
            if not (data or de or ate or compromisso_id is not None):
                de = str(hoje())

            # "Dona Helena" e "vo Helena" acham Helena; so tratamento ("vo") nao filtra
            idoso_id = None
            casados = idosos_com_nome(grupo_id, pessoa_idosa)

            if casados is not None:
                if len(casados) != 1:
                    return _nome_nao_identificado(grupo_id, casados)
                idoso_id = casados[0]["id"]

            linhas = compromissos.consultar(grupo_id, compromisso_id, data, idoso_id, de, ate)
        except ValueError as erro:
            return f"Falha na consulta da agenda: {erro}"
        except Exception as erro:
            print(f"[consultar_agenda] erro: {type(erro).__name__}", flush=True)
            return f"Falha na consulta da agenda: {type(erro).__name__}"

        if not linhas:
            return NENHUM

        return "Compromissos encontrados:\n" + "\n".join(
            ", ".join(str(valor) for valor in linha) for linha in linhas
        )

    return consultar_agenda
