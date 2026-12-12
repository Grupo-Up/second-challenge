import gc
import os
from datasets import Dataset
from dotenv import load_dotenv
from ragas import RunConfig, evaluate
from ragas.embeddings import LangchainEmbeddingsWrapper
from ragas.llms import LangchainLLMWrapper
from ragas.metrics import answer_relevancy

load_dotenv()

from app.config.modelo_llm import obter_llm
from app.rag.RAG import TOP_K, _embeddings, buscar, get_vector_store

SYSTEM_PROMPT_GUIA = """
Você é o Especialista de um grupo de apoio a uma pessoa idosa. Responde dúvidas sobre o cuidado dela com base no Guia do Cuidador.
- Responda só com base nos trechos fornecidos e cite a página no formato "(página N)".
- Se os trechos não responderem, diga: "Não sei. Essa informação não está no material disponível."
- Não invente dados, não faça diagnóstico e não cite nomes de medicamentos nem doses.
- Terceira pessoa, frases curtas, linguagem simples e empática.
"""

CASOS_DE_TESTE = [
    {
        "pergunta": "Quais cuidados devem ser tomados com a higiene pessoal da pessoa idosa acamada?",
        "gabarito": "Deve-se realizar a higiene corporal diária, mantendo a pele limpa e seca, especialmente nas áreas de dobras, para prevenir assaduras e lesões por pressão.",
    },
    {
        "pergunta": "Como prevenir quedas no ambiente domiciliar da pessoa idosa?",
        "gabarito": "Manter os ambientes bem iluminados, retirar tapetes soltos, instalar barras de apoio no banheiro e manter os locais de circulação livres de obstáculos.",
    },
    {
        "pergunta": "Como deve ser feita a mudança de posição (decúbito) para evitar feridas na pele?",
        "gabarito": "A pessoa acamada deve mudar de posição a cada duas horas, alternando entre os lados e de costas, utilizando travesseiros para apoiar e aliviar a pressão.",
    },
    {
        "pergunta": "Quais cuidados são importantes durante a alimentação de uma pessoa idosa com dificuldade para engolir?",
        "gabarito": "Manter a pessoa sentada ou bem elevada durante e após a refeição, oferecer alimentos em pequenas quantidades, devagar, e evitar deitá-la logo após comer.",
    },
]

llm = obter_llm()
dados = {"user_input": [], "retrieved_contexts": [], "response": [], "reference": []}

print("1. Coletando respostas do RAG...")
for idx, item in enumerate(CASOS_DE_TESTE, start=1):
    pergunta = item["pergunta"]
    print(f"   [{idx}/{len(CASOS_DE_TESTE)}] Buscando e respondendo...")

    docs = buscar(pergunta, k=TOP_K)
    contextos = [d.page_content for d in docs]
    trechos = "\n\n".join(
        f"[Página {d.metadata.get('page', 0) + 1}]\n{d.page_content}" for d in docs
    )

    resp = llm.invoke([
        {"role": "system", "content": SYSTEM_PROMPT_GUIA},
        {"role": "user", "content": f"Pergunta: {pergunta}\n\nTRECHOS DO GUIA:\n{trechos}"},
    ])

    dados["user_input"].append(pergunta)
    dados["retrieved_contexts"].append(contextos)
    dados["response"].append(str(resp.content).strip())
    dados["reference"].append(item["gabarito"])

get_vector_store.cache_clear()
gc.collect()

print("\n2. Avaliando Answer Relevancy com Ragas...")
resultado = evaluate(
    dataset=Dataset.from_dict(dados),
    metrics=[answer_relevancy],
    llm=LangchainLLMWrapper(llm),
    embeddings=LangchainEmbeddingsWrapper(_embeddings()),
    run_config=RunConfig(max_workers=1, timeout=180, max_retries=3),
)

print("\n=== RESULTADO ANSWER RELEVANCY ===")
print(resultado)

os.makedirs("dados", exist_ok=True)
resultado.to_pandas().to_csv("dados/qualidade_relevancy.csv", index=False)
print("\nSalvo em 'dados/qualidade_relevancy.csv'")