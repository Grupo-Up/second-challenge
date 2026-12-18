"""O grafo: o Roteador escolhe o agente e todo caminho termina em `limpar`.

    roteador -> secretario   -> (preparos, se gravou um compromisso novo) -> limpar
             -> especialista -> limpar
             -> esclarecer   -> limpar
"""

import time
from functools import lru_cache

from langgraph.graph import END, START, StateGraph

from app.agents.especialista import especialista, preparos
from app.agents.roteador import roteador
from app.agents.secretario import secretario
from app.config.configuracoes import RETER_HISTORICO
from app.database import grupos
from app.graph.estado import EstadoGrupo
from app.memory.conversas import apagar_thread, obter_memoria
from app.memory.historico import acrescentar
from app.schemas.compromisso import hoje
from app.tools.agenda import chave_do_autor, vaga_pendente, vigentes, visiveis

# Mensagem que nenhum agente atende: diz o que o assistente faz, sem LLM
RESPOSTA_ESCLARECER = (
    "Oi! Eu ajudo a organizar os compromissos de cuidado da pessoa idosa e "
    "respondo dúvidas sobre o cuidado e a agenda dela.\n\n"
    "Comece a mensagem com *!cuidador*. Por exemplo:\n"
    "• !cuidador a vó tem consulta no cardiologista quinta às 15h\n"
    "• !cuidador eu levo ela\n"
    "• !cuidador quando é a consulta?\n"
    "• !cuidador como prevenir quedas em casa?"
)


def _vistos(estado: EstadoGrupo) -> list[dict]:
    """Compromissos em aberto que a mensagem de quem escreveu pode completar."""
    return visiveis(estado.get("abertos") or {}, chave_do_autor(estado))


def no_roteador(estado: EstadoGrupo) -> dict:
    """Passa ao Roteador so a mensagem, as ultimas falas e dois sinais."""
    aberto = bool(_vistos(estado))
    pendente = vaga_pendente(estado.get("abertos") or {}, chave_do_autor(estado))

    decisao = roteador(
        mensagem=estado.get("mensagem") or "",
        historico=estado.get("historico"),
        compromisso_em_aberto=aberto,
        pendente=bool(pendente),
    )

    # Compromisso esperando dado: o Secretario atende, mesmo que o Roteador nao reconheca a resposta
    if aberto and decisao.get("rota") == "esclarecer":
        return {"rota": "secretario"}

    return decisao


def no_secretario(estado: EstadoGrupo) -> dict:
    """Passa ao Secretario so o que ele usa e devolve o que ele mudou."""
    return secretario(
        mensagem=estado.get("mensagem") or "",
        grupo_id=estado["grupo_id"],
        autor=estado.get("autor"),
        autor_id=estado.get("autor_id"),
        data_mensagem=estado.get("data_mensagem"),
        historico=estado.get("historico"),
        abertos=estado.get("abertos"),
    )


def no_especialista(estado: EstadoGrupo) -> dict:
    """Passa ao Especialista a pergunta e o compromisso em aberto, se for um so."""
    vistos = _vistos(estado)

    return especialista(
        mensagem=estado.get("mensagem") or "",
        grupo_id=estado["grupo_id"],
        historico=estado.get("historico"),
        compromisso=vistos[0] if len(vistos) == 1 else None,
        data_mensagem=estado.get("data_mensagem"),
    )


def no_preparos(estado: EstadoGrupo) -> dict:
    """Acrescenta a resposta do Secretario o preparo que o Guia indicar, se houver."""
    try:
        texto = preparos(estado.get("recem_gravado"))
    except Exception as erro:
        # Sem preparo nao e falha: a confirmacao do compromisso segue igual
        print("falha ao buscar preparos:", type(erro).__name__, flush=True)
        texto = None

    # So o resultado: o texto do preparo e conteudo de saude
    print("preparos:", "acrescentado" if texto else "nenhum", flush=True)

    if not texto:
        return {}

    return {"resposta": f"{estado.get('resposta')}\n\nSegundo o Guia do Cuidador: {texto}"}


def esclarecer(_estado: EstadoGrupo) -> dict:
    return {"resposta": RESPOSTA_ESCLARECER}


def limpar(estado: EstadoGrupo) -> dict:
    """Ultimo no: guarda a troca no historico, descarta o texto cru e os compromissos esquecidos."""
    atualizacao = {
        "historico": acrescentar(
            estado.get("historico"),
            estado.get("mensagem"),
            estado.get("autor"),
            estado.get("resposta"),
        ),
        "abertos": vigentes(estado.get("abertos"), estado.get("data_mensagem")),
    }

    if not RETER_HISTORICO:
        atualizacao["mensagem"] = ""

    return atualizacao


def rumo_apos_roteador(estado: EstadoGrupo) -> str:
    """A rota ja vem validada pelo Roteador; qualquer outra coisa vira `esclarecer`."""
    rota = estado.get("rota")
    return rota if rota in ("secretario", "especialista") else "esclarecer"


def rumo_apos_secretario(estado: EstadoGrupo) -> str:
    """Compromisso novo gravado: uma passagem pelo Especialista, sem volta."""
    return "preparos" if estado.get("recem_gravado") else "limpar"


def cronometrar(nome, no):
    """Loga quanto tempo o no levou. So o nome e os segundos."""

    def cronometrado(estado: EstadoGrupo) -> dict:
        inicio = time.perf_counter()
        try:
            return no(estado)
        finally:
            print(f"latencia: {nome} {time.perf_counter() - inicio:.2f} s", flush=True)

    return cronometrado


def montar_grafo():
    """Monta o construtor do grafo, ainda sem compilar."""
    construtor = StateGraph(EstadoGrupo)

    for nome, no in (
        ("roteador", no_roteador),
        ("secretario", no_secretario),
        ("preparos", no_preparos),
        ("especialista", no_especialista),
        ("esclarecer", esclarecer),
        ("limpar", limpar),
    ):
        construtor.add_node(nome, cronometrar(nome, no))

    construtor.add_edge(START, "roteador")
    construtor.add_conditional_edges(
        "roteador",
        rumo_apos_roteador,
        {
            "secretario": "secretario",
            "especialista": "especialista",
            "esclarecer": "esclarecer",
        },
    )

    construtor.add_conditional_edges(
        "secretario",
        rumo_apos_secretario,
        {"preparos": "preparos", "limpar": "limpar"},
    )
    construtor.add_edge("preparos", "limpar")
    construtor.add_edge("especialista", "limpar")
    construtor.add_edge("esclarecer", "limpar")
    construtor.add_edge("limpar", END)

    return construtor


@lru_cache(maxsize=1)
def obter_grafo():
    """Compilado na primeira mensagem e reaproveitado. O estado mora no checkpointer."""
    return montar_grafo().compile(checkpointer=obter_memoria())


def processar(mensagem, data_mensagem=None, grupo=None, autor=None, autor_id=None):
    """Executa o grafo sobre uma mensagem do grupo.

    `grupo` (o JID do WhatsApp) vira o `thread_id` e o registro em `grupos`:
    separa a conversa e a agenda de cada familia. `autor_id` e o id do
    WhatsApp de quem escreveu: identifica o cuidador.
    """
    thread = grupo or "sem-grupo"
    inicio = time.perf_counter()

    estado = obter_grafo().invoke(
        {
            "mensagem": mensagem,
            "data_mensagem": str(data_mensagem or hoje()),
            "autor": autor,
            "autor_id": autor_id,
            "grupo_id": grupos.obter_ou_criar(thread),
            # Zerados a cada mensagem: nao podem vir da mensagem anterior
            "rota": None,
            "resposta": None,
            "gravacao": None,
            "recem_gravado": None,
            "compromisso": None,
            "pendente": None,
            "encerrado": False,
        },
        config={"configurable": {"thread_id": thread}},
    )

    print(f"latencia: total {time.perf_counter() - inicio:.2f} s", flush=True)

    resultado = {
        "resposta": estado.get("resposta"),
        "compromisso": estado.get("compromisso"),
        "rota": estado.get("rota"),
        # O que a tool de agenda devolveu, para o log
        "gravacao": estado.get("gravacao"),
        "encerrado": bool(estado.get("encerrado")),
    }

    # Gravou e nao sobrou compromisso em aberto: o thread nao volta a ser
    # lido. Apagar tira do disco o conteudo daquela conversa.
    if resultado["encerrado"] and not estado.get("abertos") and not RETER_HISTORICO:
        try:
            apagar_thread(thread)
        except Exception as erro:
            # Falha de limpeza nao derruba uma resposta pronta. So o tipo.
            print("falha ao limpar o thread:", type(erro).__name__, flush=True)

    return resultado
