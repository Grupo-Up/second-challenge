"""Variaveis de ambiente e caminhos do projeto. Unico lugar que le o .env."""

import os
from pathlib import Path

from dotenv import load_dotenv

RAIZ = Path(__file__).resolve().parents[2]

load_dotenv(RAIZ / ".env")

# --- caminhos ---
# dados/ tem conteudo de saude: fica fora do git
PASTA_DADOS = RAIZ / "dados"
ARQUIVO_AGENDA = PASTA_DADOS / "agenda.sqlite"
ARQUIVO_CONVERSAS = Path(os.environ.get("CHECKPOINT_DB", PASTA_DADOS / "conversas.sqlite"))
PDF_GUIA = RAIZ / "arquivos" / "Guia_do_cuidador_-_Versao_Digital.pdf"
CREDENCIAIS_WEB = RAIZ / "credentials_web.json"

# --- LLM ---
GROQ_MODEL = os.environ.get("GROQ_MODEL", "openai/gpt-oss-20b")
# Raciocinio do gpt-oss: low gasta menos tokens; medium e o padrao do Groq
GROQ_REASONING_EFFORT = os.environ.get("GROQ_REASONING_EFFORT", "low").strip() or None
# Execucoes de um agente antes de desistir: a primeira e duas correcoes
MAX_TENTATIVAS = 3
# Voltas de tool-calling por execucao: sem teto, a LLM pode chamar a tool sem parar
MAX_CHAMADAS = 2

# --- privacidade ---
# 1 = nao apaga o estado das conversas; so para desenvolvimento
RETER_HISTORICO = os.environ.get("RETER_HISTORICO") == "1"
# 1 = loga compromisso e resposta; desligado por padrao (dado de saude)
DEBUG_AGENTES = os.environ.get("DEBUG_AGENTES") == "1"

# --- acesso a API ---
# Chave que o bot envia no Authorization: Bearer; vazia = /agente recusa tudo
API_KEY = (os.environ.get("API_KEY") or "").strip()
# 1 = liga /docs, /redoc e /openapi.json; so para desenvolvimento
EXPOR_DOCS = os.environ.get("EXPOR_DOCS") == "1"

# --- Google Calendar ---
SCOPES = ["https://www.googleapis.com/auth/calendar.events"]
FUSO = "America/Sao_Paulo"
