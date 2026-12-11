
"""Endpoints que expoem os agentes ao bot do WhatsApp.

O bot envia a mensagem do grupo e recebe de volta a resposta ao grupo e o
compromisso estruturado.
"""

from fastapi import APIRouter

from app.config.configuracoes import DEBUG_AGENTES
from app.graph.grafo import processar
from app.schemas.compromisso import faltantes
from app.schemas.mensagem import Entrada, Saida
from app.tools.agenda import SUCESSO

router = APIRouter()


@router.get("/saude")
def saude():
    return {"status": "ok"}


@router.post("/agente", response_model=Saida)
def rodar(entrada: Entrada):
    print("\n--- pedido recebido, executando os agentes ---", flush=True)

    resultado = processar(
        entrada.mensagem,
        entrada.data_mensagem,
        entrada.grupo,
        entrada.autor,
        entrada.autor_id,
    )

    compromisso = resultado["compromisso"]
    pendentes = faltantes(compromisso) if compromisso else []

    # O retorno da tool traz dado de saude: sem DEBUG_AGENTES, so se houve
    # gravacao e se deu certo
    gravacao = resultado.get("gravacao")

    if not gravacao:
        agenda = "nao chamada"
    elif gravacao.startswith(SUCESSO):
        agenda = "gravada"
    else:
        agenda = "nada gravado"

    # Sem DEBUG_AGENTES, so metadados: nada do conteudo da conversa
    print(
        "rota:",
        resultado.get("rota") or "-",
        "| campos ausentes:",
        ", ".join(pendentes) if pendentes else "nenhum",
        "| compromisso encerrado:",
        "sim" if resultado.get("encerrado") else "nao",
        "| agenda:",
        agenda,
        flush=True,
    )

    if DEBUG_AGENTES:
        print("\nCOMPROMISSO:", flush=True)
        for campo, valor in (compromisso or {}).items():
            print(f"  {campo}: {valor}", flush=True)

        if gravacao:
            print("\nRETORNO DA AGENDA:", flush=True)
            print(" ", gravacao, flush=True)

        print("\nRESPOSTA AO GRUPO:", flush=True)
        print(resultado["resposta"], flush=True)

    return {
        "resposta": resultado["resposta"],
        "compromisso": compromisso,
        "faltantes": pendentes,
        "rota": resultado.get("rota"),
    }
