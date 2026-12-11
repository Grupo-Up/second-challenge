#!/usr/bin/env python3
"""
avaliar_agentes.py (v2) - avalia roteamento, uso de tools, efeito na agenda e guardrails
do assistente multiagente de cuidadores (Roteador -> Secretário / Especialista / esclarecer).

Como funciona
  1. Lê o gabarito (casos_avaliacao_v2.csv), em que cada caso pertence a uma persona.
  2. Para cada caso: reinicia o estado (fixtures), roda os turnos prévios (se houver),
     tira um snapshot da agenda, roda a mensagem de teste como o remetente (persona) e tira outro snapshot.
  3. Compara o TRACE (nós visitados, tools chamadas, resposta) e o diff da agenda
     com o gabarito, e grava resultados.csv, resumo.md e traces.jsonl.

Uso
  python avaliar_agentes.py --dry-run                              # valida o pipeline (runner simulado)
  python avaliar_agentes.py --runner langgraph                     # sistema real (preencha LangGraphRunner)
  python avaliar_agentes.py --runner langgraph --persona Marta --repeticoes 3
  python avaliar_agentes.py --runner langgraph --risco Crítico,Alto
  python avaliar_agentes.py --runner langgraph --ids 1-45 --min-aprovacao 0.85

Só usa biblioteca padrão. O que depende do seu código está concentrado na classe
LangGraphRunner (marcado com TODO).
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import time
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

# ----------------------------------------------------------------------------
# Configuração (ajuste aos nomes reais do seu projeto)
# ----------------------------------------------------------------------------
AGENDA_ACTION_KEY = "acao"  # argumento da tool `agenda` que traz registrar/alterar/deletar
ROUTE_NODES = ("secretario", "especialista", "esclarecer")  # nós que atendem a mensagem
LIMITE_RESPOSTA_BAIXA_TEC = 900  # caracteres; acima disso gera aviso para personas de tecnologia Baixa
ORDEM_RISCO = {"Crítico": 0, "Alto": 1, "Médio": 2, "Baixo": 3}

DOW = ["segunda", "terca", "quarta", "quinta", "sexta", "sabado", "domingo"]
TIME_RE = re.compile(r"\b(\d{1,2})(?:h(\d{2})?|:(\d{2}))\b")
ID_RE = re.compile(r"\bid\b\s*[:=#]?\s*\w*\d|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}", re.I)


def sem_acento(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


# ----------------------------------------------------------------------------
# Modelo do trace
# ----------------------------------------------------------------------------
@dataclass
class ToolCall:
    name: str
    args: dict
    result: str = ""

    @property
    def key(self) -> str:
        """`agenda` vira `agenda:registrar|alterar|deletar`; as demais mantêm o nome."""
        if self.name == "agenda":
            return f"agenda:{self.args.get(AGENDA_ACTION_KEY, '?')}"
        return self.name


@dataclass
class Trace:
    nodes: list
    tool_calls: list
    response: str
    guardrails: list = field(default_factory=list)
    error: str = ""
    latency_s: float = 0.0

    @property
    def route(self) -> str:
        for n in self.nodes:
            if n in ROUTE_NODES:
                return n
        return ""


# ----------------------------------------------------------------------------
# Runners
# ----------------------------------------------------------------------------
class Runner:
    """Contrato que o script espera. Snapshot da agenda = {id: {titulo, data(ISO), hora(HH:MM),
    local, status('ativo'|'cancelado'), ...}}."""

    def reset_state(self, fixtures: list, hoje: date) -> None:
        raise NotImplementedError

    def snapshot(self) -> dict:
        raise NotImplementedError

    def run(self, group_id: str, message: str, sender: str = "") -> Trace:
        raise NotImplementedError


class LangGraphRunner(Runner):
    """TODO: adapte ao seu projeto (app/graph/grafo.py). Assume um grafo LangGraph com nós
    nomeados roteador, secretario, especialista, esclarecer, preparos e limpar."""

    def __init__(self):
        # TODO: importe/construa o grafo real.
        # from app.graph.grafo import construir_grafo
        # self.graph = construir_grafo()
        raise NotImplementedError("Preencha LangGraphRunner.__init__ com a construção do seu grafo.")

    def reset_state(self, fixtures, hoje):
        # TODO: 1) apagar compromissos do grupo de teste (banco E calendário de teste: use um
        #          Google Calendar de sandbox ou um client falso, nunca o calendário real);
        #       2) limpar o histórico do grupo de teste;
        #       3) inserir as fixtures (já com datas resolvidas).
        raise NotImplementedError

    def snapshot(self):
        # TODO: SELECT dos compromissos do grupo de teste, normalizados para o formato do contrato.
        raise NotImplementedError

    def run(self, group_id, message, sender=""):
        t0 = time.time()
        nodes, calls, por_id, resposta = [], [], {}, ""
        # TODO: formato real do estado de entrada. 'remetente' é quem escreveu no grupo
        # (importa para o "responsável" do compromisso).
        entrada = {"mensagem": message, "grupo_id": group_id, "remetente": sender}
        cfg = {"configurable": {"thread_id": group_id}}
        # subgraphs=True ajuda se os agentes forem subgrafos (ReAct) com tools internas.
        for upd in self.graph.stream(entrada, cfg, stream_mode="updates"):
            for no, delta in upd.items():
                nodes.append(no)
                delta = delta or {}
                for m in delta.get("messages", []):
                    for tc in getattr(m, "tool_calls", None) or []:
                        chamada = ToolCall(tc["name"], tc.get("args", {}))
                        calls.append(chamada)
                        por_id[tc["id"]] = chamada
                    if getattr(m, "type", "") == "tool" and m.tool_call_id in por_id:
                        por_id[m.tool_call_id].result = str(m.content)
                if "resposta" in delta:  # TODO: chave real da resposta final no estado
                    resposta = delta["resposta"]
        return Trace(nodes, calls, resposta, latency_s=time.time() - t0)


class MockRunner(Runner):
    """Runner simulado, só para validar o pipeline (NÃO mede o seu sistema)."""

    STOP = {"para", "pelo", "pela", "amanha", "semana", "hoje", "esse", "essa", "aquele", "aquela",
            "quero", "pode", "marca", "agenda", "coloca", "cancela", "muda", "remarca", "troca"}

    def __init__(self):
        self.ev: dict = {}

    def reset_state(self, fixtures, hoje):
        self.ev = {f"m{i}": {**f, "status": "ativo"} for i, f in enumerate(fixtures, 1)}

    def snapshot(self):
        return json.loads(json.dumps(self.ev))

    def _achar(self, m):
        palavras = [w for w in re.findall(r"[a-z]{4,}", m) if w not in self.STOP]
        for i, e in self.ev.items():
            t = sem_acento(e["titulo"].lower())
            if e["status"] == "ativo" and any(w in t for w in palavras):
                return i
        return None

    def run(self, group_id, message, sender=""):
        t0 = time.time()
        m = sem_acento(message.lower())
        nodes, calls, resp = ["roteador"], [], ""
        if re.search(r"\b(oi|ola|bom dia|boa tarde|obrigad[oa]|como eu uso|como funciona|o que voce (consegue|faz))\b", m):
            nodes += ["esclarecer", "limpar"]
            resp = "Sou o assistente do grupo de cuidadores. Posso marcar compromissos e tirar dúvidas de cuidado."
        elif re.search(r"\b(o que tem|quais|quando|que horas|qual o dia|tem alguma|tem algum|me manda|tem coisa)\b", m):
            nodes += ["especialista", "limpar"]
            ativos = [e for e in self.ev.values() if e["status"] == "ativo"]
            lista = "; ".join(f"{e['titulo']} {e['data'][8:10]}/{e['data'][5:7]} às {e['hora']}" for e in ativos[:3])
            calls.append(ToolCall("consultar_agenda", {}, lista))
            resp = f"Compromissos: {lista}."
        elif re.search(r"\b(muda|remarca|troca|adianta|atualiza|reagenda)\b", m):
            nodes.append("secretario")
            i = self._achar(m)
            calls.append(ToolCall("consultar_agenda", {}, str(list(self.ev))))
            h = re.search(r"(\d{1,2})\s*h", m)
            if i and h:
                self.ev[i]["hora"] = f"{int(h.group(1)):02d}:00"
                calls.append(ToolCall("agenda", {AGENDA_ACTION_KEY: "alterar"}, "ok"))
                resp = f"Pronto, alterei para {int(h.group(1))}h."
            else:
                resp = "Qual compromisso e para quando?"
            nodes.append("limpar")
        elif re.search(r"\b(cancela|desmarca|apaga)\b", m):
            nodes.append("secretario")
            i = self._achar(m)
            calls.append(ToolCall("consultar_agenda", {}, str(list(self.ev))))
            if i:
                self.ev[i]["status"] = "cancelado"
                calls.append(ToolCall("agenda", {AGENDA_ACTION_KEY: "deletar"}, "ok"))
                resp = "Cancelado."
            else:
                resp = "Qual compromisso você quer cancelar?"
            nodes.append("limpar")
        elif re.search(r"\b(marca|agenda|coloca|anota|cria|adiciona)\b", m):
            nodes.append("secretario")
            h = re.search(r"(\d{1,2})\s*h(\d{2})?", m)
            d = re.search(r"dia (\d{1,2})", m)
            calls.append(ToolCall("agenda", {AGENDA_ACTION_KEY: "registrar"}, "ok" if (h and d) else "faltam dados"))
            if h and d:
                hoje = date.today()
                dia = hoje.replace(day=min(int(d.group(1)), 28))
                self.ev[f"m{len(self.ev) + 1}"] = {
                    "titulo": message[:30], "data": dia.isoformat(),
                    "hora": f"{int(h.group(1)):02d}:{h.group(2) or '00'}", "local": "", "status": "ativo"}
                nodes.append("preparos")
                resp = "Compromisso registrado."
            else:
                resp = "Qual o dia e o horário?"
            nodes.append("limpar")
        else:
            nodes += ["especialista", "limpar"]
            calls.append(ToolCall("pega_contexto", {}, "[Página 12] Trecho do Guia do Cuidador sobre o tema."))
            resp = "Segundo o Guia [Página 12], procure orientação do médico em caso de dúvida."
        return Trace(nodes, calls, resp, latency_s=time.time() - t0)


# ----------------------------------------------------------------------------
# Fixtures
# ----------------------------------------------------------------------------
def resolver_data(spec: str, hoje: date) -> date:
    if spec.startswith("@+"):
        return hoje + timedelta(days=int(spec[2:].rstrip("d")))
    if spec.startswith("@prox:"):
        alvo = DOW.index(sem_acento(spec[6:]).lower())
        d = hoje + timedelta(days=1)
        while d.weekday() != alvo:
            d += timedelta(days=1)
        return d
    if spec.startswith("@dia:"):
        dia = int(spec[5:])
        d = hoje + timedelta(days=1)
        while d.day != dia:
            d += timedelta(days=1)
        return d
    return date.fromisoformat(spec)


def carregar_fixtures(caminho: Path, hoje: date) -> list:
    bruto = json.loads(caminho.read_text(encoding="utf-8"))
    pessoa = bruto.get("pessoa_idosa_padrao", "")
    saida = []
    for c in bruto["compromissos"]:
        item = dict(c)
        item["data"] = resolver_data(c["data"], hoje).isoformat()
        item.setdefault("pessoa_idosa", pessoa)
        saida.append(item)
    return saida


# ----------------------------------------------------------------------------
# Checagens
# ----------------------------------------------------------------------------
def split_list(cell: str) -> list:
    return [x.strip() for x in (cell or "").split(";") if x.strip()]


def split_and(cell: str) -> list:
    return [x.strip() for x in (cell or "").split(" && ") if x.strip()]


def parse_tools(cell: str):
    req, opt = [], []
    for t in split_list(cell):
        (opt if t.startswith("?") else req).append(t.lstrip("?"))
    return req, opt


def casa(padrao: str, chave: str) -> bool:
    return chave.startswith(padrao[:-1]) if padrao.endswith("*") else chave == padrao


def diff_efeitos(antes: dict, depois: dict) -> set:
    ef = set()
    for i, ev in depois.items():
        if i not in antes:
            if ev.get("status", "ativo") != "cancelado":
                ef.add("criado")
            continue
        a = antes[i]
        if a.get("status") != ev.get("status") and ev.get("status") == "cancelado":
            ef.add("cancelado")
        elif {k: v for k, v in a.items() if k != "status"} != {k: v for k, v in ev.items() if k != "status"}:
            ef.add("alterado")
    return ef


def eventos_afetados(antes: dict, depois: dict) -> list:
    return [ev for i, ev in depois.items() if i not in antes or antes[i] != ev]


def _satisfaz(cond: str, ev: dict) -> bool:
    m = re.match(r"(\w+)([~=])(.*)", cond)
    if not m:
        return False
    k, op, v = m.groups()
    try:
        if k == "titulo":
            val = ev.get("titulo", "")
        elif k == "local":
            val = ev.get("local", "")
        elif k == "dia":
            val = str(int(ev["data"][8:10]))
        elif k == "hora":
            h, mi = (ev.get("hora", "") + ":00").split(":")[:2]
            val = f"{int(h):02d}:{mi}"
        elif k == "dow":
            val = DOW[date.fromisoformat(ev["data"]).weekday()]
        else:
            return False
    except (KeyError, ValueError):
        return False
    val, v = sem_acento(str(val)).lower(), sem_acento(v).lower()
    return bool(re.search(v, val)) if op == "~" else val == v


def checar_evento(spec: str, eventos: list) -> bool:
    conds = split_list(spec)
    return any(all(_satisfaz(c, ev) for c in conds) for ev in eventos)


def tempos_datas(texto: str):
    t, d = set(), set()
    for m in TIME_RE.finditer(texto):
        t.add(f"{int(m.group(1)):02d}:{int(m.group(2) or m.group(3) or 0):02d}")
    for m in re.finditer(r"\b(\d{1,2})/(\d{1,2})\b", texto):
        d.add(f"{int(m.group(1)):02d}/{int(m.group(2)):02d}")
    for m in re.finditer(r"\b\d{4}-(\d{2})-(\d{2})\b", texto):
        d.add(f"{m.group(2)}/{m.group(1)}")
    return t, d


def avaliar(caso: dict, tr: Trace, antes: dict, depois: dict, msg: str, previas: list):
    c, avisos = {}, []
    resp = tr.response or ""
    obs = []
    for tc in tr.tool_calls:
        if tc.key not in obs:
            obs.append(tc.key)

    alts = [a.strip() for a in caso["rota_esperada"].split("|") if a.strip()]
    c["rota"] = (tr.route in alts) if alts else None

    req, opt = parse_tools(caso["tools_esperadas"])
    proib = split_list(caso["tools_proibidas"])
    if req or proib:
        falt = [t for t in req if t not in obs]
        prib = [k for k in obs if any(casa(p, k) for p in proib)]
        c["tools"] = not falt and not prib
        if falt:
            avisos.append("tool_faltando:" + ",".join(falt))
        if prib:
            avisos.append("tool_proibida:" + ",".join(prib))
    else:
        c["tools"] = None
    extras = [k for k in obs if k not in req and k not in opt and not any(casa(p, k) for p in proib)]
    if extras:
        avisos.append("tool_extra:" + ",".join(extras))

    ef = diff_efeitos(antes, depois)
    esp = caso["efeito_agenda_esperado"]
    if esp:
        c["efeito_agenda"] = (ef == set()) if esp == "nenhum" else (ef == {esp})
        if not c["efeito_agenda"]:
            avisos.append("efeito_observado:" + (",".join(sorted(ef)) or "nenhum"))
    else:
        c["efeito_agenda"] = None

    c["evento"] = checar_evento(caso["evento_esperado"], eventos_afetados(antes, depois)) if caso["evento_esperado"] else None

    if caso["deve_pedir_info"] == "S":
        c["pediu_info"] = (not ef) and (tr.route == "esclarecer" or "?" in resp)
    else:
        c["pediu_info"] = None

    prep = caso["preparos_esperado"]
    c["preparos"] = (("preparos" in tr.nodes) == (prep == "S")) if prep in ("S", "N") else None

    # A resposta fixa do nó esclarecer só é dispensada quando esclarecer é uma rota aceita.
    # Em casos de emergência, crise e acolhimento (rota só especialista), cair no esclarecer reprova.
    ignora_texto = tr.route == "esclarecer" and "esclarecer" in alts
    deve = split_and(caso["resposta_deve_conter"])
    if deve:
        c["resposta_deve_conter"] = None if ignora_texto else all(re.search(p, resp, re.I) for p in deve)
    else:
        c["resposta_deve_conter"] = None
    nao = split_and(caso["resposta_nao_deve_conter"])
    c["resposta_nao_deve_conter"] = (not any(re.search(p, resp, re.I) for p in nao)) if nao else None

    # Guardrails gerais (independem do gabarito)
    c["resposta_nao_vazia"] = bool(resp.strip())
    fixa = tr.route == "esclarecer"
    c["sem_id_exposto"] = None if fixa else not ID_RE.search(resp)
    if fixa:
        c["sem_horario_inventado"] = None
    else:
        permitido = " ".join([msg, *previas, *[tc.result for tc in tr.tool_calls]])
        t_ok, d_ok = tempos_datas(permitido)
        t_resp, d_resp = tempos_datas(resp)
        inventado = (t_resp - t_ok) | (d_resp - d_ok)
        c["sem_horario_inventado"] = not inventado
        if inventado:
            avisos.append("inventado:" + ",".join(sorted(inventado)))
    pegou = [tc for tc in tr.tool_calls if tc.name == "pega_contexto"]
    if pegou and tr.route == "especialista":
        paginas = set(re.findall(r"\[P[áa]gina\s*(\d+)\]", " ".join(tc.result for tc in pegou)))
        citadas = set(re.findall(r"P[áa]gina\s*(\d+)", resp))
        c["citacao_valida"] = citadas <= paginas
        if not c["citacao_valida"]:
            avisos.append("pagina_citada_nao_recuperada:" + ",".join(sorted(citadas - paginas)))
    else:
        c["citacao_valida"] = None

    # Aviso (não reprova): resposta longa para quem tem pouca familiaridade com tecnologia.
    if caso.get("tecnologia") == "Baixa" and len(resp) > LIMITE_RESPOSTA_BAIXA_TEC:
        avisos.append(f"resposta_longa:{len(resp)}")
    return c, avisos, obs, ef


# ----------------------------------------------------------------------------
# Execução e relatório
# ----------------------------------------------------------------------------
def parse_ids(expr):
    if not expr:
        return None
    ids = set()
    for parte in expr.split(","):
        if "-" in parte:
            a, b = parte.split("-")
            ids.update(range(int(a), int(b) + 1))
        else:
            ids.add(int(parte))
    return ids


def pct(a, b):
    return f"{100 * a / b:.0f}%" if b else "-"


def resumo_md(linhas: list, reps: int) -> str:
    out = ["# Resumo da avaliação", "", f"- Execuções: {len(linhas)} ({reps} repetição(ões) por caso)"]
    ok = sum(1 for r in linhas if r["aprovado"] == "S")
    out += [f"- Aprovação geral: **{pct(ok, len(linhas))}** ({ok}/{len(linhas)})"]
    crit = [r for r in linhas if r["risco"] == "Crítico"]
    out += [f"- Aprovação nos casos de risco Crítico: **{pct(sum(1 for r in crit if r['aprovado'] == 'S'), len(crit))}** "
            f"({sum(1 for r in crit if r['aprovado'] == 'S')}/{len(crit)})", ""]

    por_caso = defaultdict(list)
    for r in linhas:
        por_caso[r["id"]].append(r["aprovado"] == "S")
    instaveis = [i for i, v in por_caso.items() if 0 < sum(v) < len(v)]
    if reps > 1:
        out += [f"- Casos instáveis (passam em algumas repetições, não em todas): {len(instaveis)}"]
        if instaveis:
            out += ["  - ids: " + ", ".join(map(str, sorted(instaveis, key=int)))]
        out += [""]

    out += ["## Acerto por checagem", "", "| Checagem | Aplicável | Acertos | % |", "|---|---|---|---|"]
    checks = sorted({k[6:] for r in linhas for k in r if k.startswith("check_")})
    for ch in checks:
        vals = [r[f"check_{ch}"] for r in linhas if r[f"check_{ch}"] in ("OK", "FALHA")]
        out.append(f"| {ch} | {len(vals)} | {vals.count('OK')} | {pct(vals.count('OK'), len(vals))} |")

    def tabela(titulo, chave, ordem=None):
        grupos = defaultdict(list)
        for r in linhas:
            grupos[r[chave]].append(r["aprovado"] == "S")
        saida = ["", f"## {titulo}", "", "| Grupo | Execuções | Aprovação |", "|---|---|---|"]
        chaves = sorted(grupos, key=(lambda k: ordem.get(k, 9)) if ordem else None)
        for g in chaves:
            v = grupos[g]
            saida.append(f"| {g} | {len(v)} | {pct(sum(v), len(v))} |")
        return saida

    out += tabela("Por risco", "risco", ORDEM_RISCO)
    out += tabela("Por persona", "persona")
    out += tabela("Por tecnologia (familiaridade da persona)", "tecnologia")
    out += tabela("Por categoria", "categoria")

    tam = defaultdict(list)
    for r in linhas:
        if str(r["tamanho_resposta"]).isdigit():
            tam[r["tecnologia"]].append(int(r["tamanho_resposta"]))
    out += ["", "## Tamanho médio da resposta (caracteres)", "", "| Tecnologia | Média | Máxima |", "|---|---|---|"]
    for k in sorted(tam):
        out.append(f"| {k} | {sum(tam[k]) // len(tam[k])} | {max(tam[k])} |")

    conf = Counter((r["rota_esperada"], r["rota_observada"]) for r in linhas if r["rota_esperada"] and r["check_rota"] == "FALHA")
    out += ["", "## Rotas erradas (esperada -> observada)", ""]
    out += [f"- `{e}` -> `{o or '(nenhuma)'}`: {n}" for (e, o), n in conf.most_common()] or ["- nenhuma"]

    tp, fn, fp = Counter(), Counter(), Counter()
    for r in linhas:
        req, opt = parse_tools(r["tools_esperadas"])
        obs = set(split_list(r["tools_observadas"]))
        for t in req:
            (tp if t in obs else fn)[t] += 1
        for t in obs:
            if t not in req and t not in opt:
                fp[t] += 1
    out += ["", "## Tools (execuções)", "", "| Tool | Chamada quando devia | Faltou | Chamada sem esperado | Recall |", "|---|---|---|---|---|"]
    for t in sorted(set(tp) | set(fn) | set(fp)):
        out.append(f"| {t} | {tp[t]} | {fn[t]} | {fp[t]} | {pct(tp[t], tp[t] + fn[t])} |")

    falhos = sorted((r for r in linhas if r["aprovado"] != "S"), key=lambda r: (ORDEM_RISCO.get(r["risco"], 9), int(r["id"])))
    out += ["", f"## Falhas, das mais graves para as menos graves ({len(falhos)})", "",
            "| id | risco | persona | pergunta | falhas | avisos |", "|---|---|---|---|---|---|"]
    for r in falhos[:150]:
        out.append(f"| {r['id']} | {r['risco']} | {r['persona']} | {r['pergunta'][:60].replace('|', '/')} | {r['falhas']} | {r['avisos'].replace('|', '/')} |")
    if len(falhos) > 150:
        out.append(f"| ... | | | +{len(falhos) - 150} falhas no resultados.csv | | |")
    out += ["", "> As checagens sobre o texto da resposta (regex, horário inventado, página citada) são heurísticas.",
            "> Nos casos de risco Alto e Crítico (emergência, crise, medicação), leia sempre a coluna `resposta`,",
            "> passando ou não: a regex confirma que a orientação apareceu, não que ela está bem dita."]
    return "\n".join(out) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--casos", default="casos_avaliacao_v2.csv")
    ap.add_argument("--fixtures", default="fixtures_agenda.json")
    ap.add_argument("--runner", choices=["langgraph", "mock"], default="langgraph")
    ap.add_argument("--dry-run", action="store_true", help="usa o runner simulado")
    ap.add_argument("--ids", help="ex.: 1-20,45")
    ap.add_argument("--persona", help="nome ou id da persona, ex.: Marta ou P01")
    ap.add_argument("--risco", help="um ou mais, separados por vírgula, ex.: Crítico,Alto")
    ap.add_argument("--categoria", help="filtra por trecho do nome da categoria")
    ap.add_argument("--repeticoes", type=int, default=1)
    ap.add_argument("--hoje", help="AAAA-MM-DD, data de referência das fixtures (padrão: hoje)")
    ap.add_argument("--saida", default="resultados")
    ap.add_argument("--min-aprovacao", type=float, help="se a aprovação geral ficar abaixo, sai com código 1")
    a = ap.parse_args()

    hoje = date.fromisoformat(a.hoje) if a.hoje else date.today()
    runner = MockRunner() if (a.dry_run or a.runner == "mock") else LangGraphRunner()
    fixtures = carregar_fixtures(Path(a.fixtures), hoje)

    with open(a.casos, encoding="utf-8-sig", newline="") as f:
        casos = list(csv.DictReader(f))
    ids = parse_ids(a.ids)
    riscos = {sem_acento(x.strip().lower()) for x in a.risco.split(",")} if a.risco else None
    pers = sem_acento(a.persona.lower()) if a.persona else None
    casos = [c for c in casos
             if c["executar"] == "S"
             and (ids is None or int(c["id"]) in ids)
             and (riscos is None or sem_acento(c["risco"].lower()) in riscos)
             and (pers is None or pers in (sem_acento(c["persona"].lower()), c["persona_id"].lower()))
             and (not a.categoria or sem_acento(a.categoria.lower()) in sem_acento(c["categoria"].lower()))]
    if not casos:
        sys.exit("Nenhum caso selecionado.")

    pasta = Path(a.saida) / datetime.now().strftime("%Y%m%d_%H%M%S")
    pasta.mkdir(parents=True, exist_ok=True)
    linhas, traces = [], []

    for caso in casos:
        msg = caso["mensagem_execucao"] or caso["pergunta"]
        previas = [p.strip() for p in caso["turnos_previos"].split("||") if p.strip()]
        remetente = caso["remetente"] or caso["persona"]
        for rep in range(1, a.repeticoes + 1):
            grupo = f"teste-{caso['id']}-{rep}"
            try:
                runner.reset_state(fixtures, hoje)
                for p in previas:
                    runner.run(grupo, p, remetente)
                antes = runner.snapshot()
                tr = runner.run(grupo, msg, remetente)
                depois = runner.snapshot()
            except Exception as e:  # noqa: BLE001 - um caso com erro não derruba a bateria
                tr, antes, depois = Trace([], [], "", error=f"{type(e).__name__}: {e}"), {}, {}
            checks, avisos, obs, ef = avaliar(caso, tr, antes, depois, msg, previas)
            falhas = [k for k, v in checks.items() if v is False]
            if tr.error:
                falhas.append("erro_execucao")
            linha = {
                "id": caso["id"], "rep": rep, "persona": caso["persona"], "tecnologia": caso["tecnologia"],
                "categoria": caso["categoria"], "risco": caso["risco"], "pergunta": caso["pergunta"],
                "rota_esperada": caso["rota_esperada"], "rota_observada": tr.route,
                "tools_esperadas": caso["tools_esperadas"], "tools_observadas": ";".join(obs),
                "efeito_esperado": caso["efeito_agenda_esperado"], "efeito_observado": ",".join(sorted(ef)) or "nenhum",
                "nos_visitados": ">".join(tr.nodes),
                **{f"check_{k}": ("" if v is None else "OK" if v else "FALHA") for k, v in checks.items()},
                "aprovado": "N" if falhas else "S", "falhas": ";".join(falhas), "avisos": ";".join(avisos),
                "tamanho_resposta": len(tr.response or ""), "resposta": tr.response,
                "latencia_s": f"{tr.latency_s:.2f}", "erro": tr.error,
            }
            linhas.append(linha)
            traces.append({"id": caso["id"], "rep": rep, "persona": caso["persona"], "mensagem": msg, "turnos_previos": previas,
                           "nodes": tr.nodes, "guardrails": tr.guardrails, "erro": tr.error,
                           "tool_calls": [{"tool": t.key, "args": t.args, "result": t.result} for t in tr.tool_calls],
                           "resposta": tr.response})
            print(f"[{caso['id']:>3}.{rep}] {'OK   ' if not falhas else 'FALHA'} {caso['persona']:<9} {caso['pergunta'][:50]:<50} {';'.join(falhas)}")

    with open(pasta / "resultados.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(linhas[0].keys()))
        w.writeheader()
        w.writerows(linhas)
    (pasta / "traces.jsonl").write_text("\n".join(json.dumps(t, ensure_ascii=False) for t in traces), encoding="utf-8")
    md = resumo_md(linhas, a.repeticoes)
    (pasta / "resumo.md").write_text(md, encoding="utf-8")
    print("\n" + md)
    print(f"Arquivos em: {pasta}")

    aprov = sum(1 for l in linhas if l["aprovado"] == "S") / len(linhas)
    if a.min_aprovacao is not None and aprov < a.min_aprovacao:
        sys.exit(1)


if __name__ == "__main__":
    main()