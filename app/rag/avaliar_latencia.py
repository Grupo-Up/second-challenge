import csv
import os
import statistics
import time
from dotenv import load_dotenv

load_dotenv()

from app.config.modelo_llm import obter_llm
from app.rag.RAG import TOP_K, buscar, preparar

SYSTEM_PROMPT_GUIA = """
Você é o Especialista de um grupo de apoio a uma pessoa idosa. Responde dúvidas sobre o cuidado dela com base no Guia do Cuidador.
- Responda só com base nos trechos fornecidos e cite a página no formato "(página N)".
- Se os trechos não responderem, diga: "Não sei. Essa informação não está no material disponível."
- Não invente dados, não faça diagnóstico e não cite nomes de medicamentos nem doses.
- Terceira pessoa, frases curtas, linguagem simples e empática.
"""

PERGUNTAS = [
    "Quais cuidados devem ser tomados com a higiene pessoal da pessoa idosa acamada?",
    "Como prevenir quedas no ambiente domiciliar da pessoa idosa?",
    "Como deve ser feita a mudança de posição (decúbito) para evitar feridas na pele?",
    "Quais cuidados são importantes durante a alimentação de uma pessoa idosa com dificuldade para engolir?",
]

print("Carregando índice e embeddings (warm-up)...")
preparar()
llm = obter_llm()

resultados = []
print("\nMedindo latência por consulta:")

for idx, pergunta in enumerate(PERGUNTAS, start=1):
    t0_busca = time.perf_counter()
    docs = buscar(pergunta, k=TOP_K)
    t_busca = time.perf_counter() - t0_busca

    trechos = "\n\n".join(
        f"[Página {d.metadata.get('page', 0) + 1}]\n{d.page_content}" for d in docs
    )
    mensagens = [
        {"role": "system", "content": SYSTEM_PROMPT_GUIA},
        {"role": "user", "content": f"Pergunta: {pergunta}\n\nTRECHOS DO GUIA:\n{trechos}"},
    ]

    t0_llm = time.perf_counter()
    resp = llm.invoke(mensagens)
    t_llm = time.perf_counter() - t0_llm

    t_total = t_busca + t_llm
    resultados.append({
        "pergunta": pergunta,
        "latencia_busca_s": round(t_busca, 4),
        "latencia_llm_s": round(t_llm, 4),
        "latencia_total_s": round(t_total, 4),
        "resposta_gerada": str(resp.content).strip(),
    })

    print(f"  [{idx}/{len(PERGUNTAS)}] Total: {t_total:.3f}s (Busca: {t_busca:.3f}s | LLM: {t_llm:.3f}s)")

os.makedirs("dados", exist_ok=True)
with open("dados/latencia_rag.csv", "w", newline="", encoding="utf-8") as f:
    writer = csv.DictWriter(f, fieldnames=resultados[0].keys())
    writer.writeheader()
    writer.writerows(resultados)

print("\n=== RESUMO DE LATÊNCIA ===")
print(f"Média Busca: {statistics.mean(r['latencia_busca_s'] for r in resultados):.4f} s")
print(f"Média LLM:   {statistics.mean(r['latencia_llm_s'] for r in resultados):.4f} s")
print(f"Média Total: {statistics.mean(r['latencia_total_s'] for r in resultados):.4f} s")
print("Salvo em 'dados/latencia_rag.csv'")