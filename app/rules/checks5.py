"""
C45: tempestividade consumida. Monta o grafo da linhagem (produtor -> tabela -> ... -> consumidores
finais), mede com que intervalo cada consumidor realmente lê e sugere a cadência de atualização que
ainda atende o consumidor mais exigente de TODOS os caminhos abaixo do produtor.

Heurística (limiares em rules/thresholds.yaml, seção C45):
- Leitura distinta: eventos do mesmo consumidor na mesma tabela a menos de `sessao_min` minutos contam
  como uma leitura. Necessidade do consumidor = p50 do intervalo entre leituras distintas x
  `fator_necessidade`; com menos de `leituras_min` leituras no período, o consumidor é esporádico e a
  necessidade assumida é `necessidade_esporadica_min`.
- Propagação: necessidade(tabela) = mínimo entre os consumidores dela; necessidade(job ou pipeline que
  lê e escreve) = mínimo entre as tabelas que ele escreve. Um ramo sem consumidor não limita nada.
- Sugestão: a maior cadência-padrão (`cadencias_min`) que é <= necessidade e mais lenta que a atual
  (com folga de `folga_atual` para o jitter do agendamento). Sem cadência assim, o produtor está
  limitado por um consumidor (o "binding"), que fica identificado com o caminho até ele.
"""

from __future__ import annotations

import datetime as dt
import re
from collections import defaultdict
from typing import Any

from .checks import _como_codigo, _f, _sev, _tags, simula_frequencia
from .engine import Ctx, Rule, ev, fid, finding, fmt_money, money, tx

PRODUTORES = ("JOB", "PIPELINE", "DAG")  # DAG: execuções SUBMIT_RUN de um orquestrador externo, agrupadas
TIPOS_PRODUTOR = tuple(t.lower() for t in PRODUTORES)
BI_EXTERNO = re.compile(r"(?i)power\s*bi|tableau|looker|qlik|excel|metabase|superset|thoughtspot|sigma|microstrategy|spotfire")
MAX_GRAFOS = 60  # grafos guardados por análise (lista e diagrama da aba)


def cad_txt(m: float | None, lang: str = "pt-BR", continuo: bool = False) -> str:
    pt = lang == "pt-BR"
    if continuo:
        return "contínuo" if pt else "continuous"
    if m is None:
        return "—"
    if m < 60:
        return f"{m:.0f} min"
    if m < 1440:
        h = m / 60
        return f"{h:.0f} h" if abs(h - round(h)) < 0.05 else f"{h:.1f} h".replace(".", "," if pt else ".")
    d = m / 1440
    if abs(d - 1) < 0.05:
        return "diária" if pt else "daily"
    return f"{d:.0f} dias" if pt else f"{d:.0f} days"


def intervalo_txt(m: float | None, lang: str = "pt-BR") -> str:
    """Intervalo entre leituras para frases "lê a cada ...": perto de um dia vira "1 vez por dia"."""
    pt = lang == "pt-BR"
    if m is not None and 1440 * 0.9 <= m <= 1440 * 1.1:
        return "1 vez por dia" if pt else "once a day"
    return (f"a cada ~{cad_txt(m, lang)}" if pt else f"every ~{cad_txt(m, lang)}")


def _tipo_no(chave: str) -> str:
    return chave.split(":", 1)[0]


class Grafo:
    """Grafo dirigido da linhagem. Chaves: job:<id>, pipeline:<id>, tabela:<nome>, <tipo>:<id> (o id do job é único na
    conta na prática e o workspace fica como atributo do nó)."""

    def __init__(self):
        self.nos: dict[str, dict] = {}
        self.saidas: dict[str, dict[str, dict]] = defaultdict(dict)
        self.entradas: dict[str, set[str]] = defaultdict(set)

    def no(self, chave: str, **attrs) -> dict:
        n = self.nos.setdefault(chave, {"id": chave})
        n.update({k: v for k, v in attrs.items() if v is not None})
        return n

    def liga(self, de: str, para: str, st: dict) -> None:
        self.saidas[de][para] = st
        self.entradas[para].add(de)

    def intermediario(self, chave: str) -> bool:
        return bool(self.saidas.get(chave)) and _tipo_no(chave) in TIPOS_PRODUTOR


def _consumidor(r: dict, apps: dict) -> tuple[str, str, str | None]:
    """Chave, subtipo e aplicação cliente do leitor de uma aresta de leitura."""
    tipo, ent, ws = r["ent_tipo"], str(r["ent_id"]), str(r.get("workspace_id") or "")
    if tipo in PRODUTORES:
        return f"{tipo.lower()}:{ent}", tipo, None
    app = apps.get((r["tabela"], ent)) if tipo == "USUARIO" else None
    if app and BI_EXTERNO.search(app):
        return f"bi_externo:{app}:{ent}", "BI_EXTERNO", app
    return f"{tipo.lower()}:{ent}", tipo, app


def construir(rows_lin: list[dict], rows_cons: list[dict] | None = None) -> Grafo:
    g = Grafo()
    apps = {(r["tabela"], str(r["created_by"])): r.get("client_application") for r in rows_cons or []}
    for r in rows_lin:
        st = {"sessoes": int(_f(r.get("sessoes"))), "dias": int(_f(r.get("dias"))),
              "p50_min": _f(r["p50_min"]) if r.get("p50_min") is not None else None,
              "p90_min": _f(r["p90_min"]) if r.get("p90_min") is not None else None,
              "ultima": r.get("ultima"), "ultimas": list(r.get("ultimas") or []), "horas": _horas(r.get("horas")),
              "usuarios": int(_f(r.get("usuarios"))), "exemplos_usuarios": list(r.get("exemplos_usuarios") or [])}
        t = f"tabela:{r['tabela']}"
        g.no(t, tipo="tabela", subtipo="TABELA", nome=r["tabela"])
        if r["evento"] == "escrita":
            p = f"{r['ent_tipo'].lower()}:{r['ent_id']}"
            g.no(p, tipo="produtor", subtipo=r["ent_tipo"], objeto_id=str(r["ent_id"]), workspace_id=str(r["workspace_id"]))
            g.liga(p, t, st)
        else:
            c, sub, app = _consumidor(r, apps)
            n = g.no(c, subtipo=sub, objeto_id=str(r["ent_id"]), app=app)
            n.setdefault("tipo", "produtor" if sub in PRODUTORES else "consumidor")
            n.setdefault("workspace_id", str(r.get("workspace_id") or ""))
            g.liga(t, c, st)
    return g


def _resumo_dags(prods) -> dict | None:
    """DAGs do orquestrador externo vistos como produtores e execuções por DAG. Perto de 1 execução por DAG, o
    run_name não agrupou (regex_run_name a calibrar): cada disparo continua um produtor sem cadência."""
    ex = [_f(r.get("execucoes")) for r in prods if r.get("tipo") == "dag"]
    return {"produtores": len(ex), "execucoes_media": round(sum(ex) / len(ex), 1)} if ex else None


def tabelas_cortadas(rows_lin: list[dict]) -> set[str]:
    """Tabelas que perderam arestas no limite da consulta: menos linhas lidas do que `arestas_tabela` diz que havia."""
    lidas: dict[tuple[str, str], int] = defaultdict(int)
    total: dict[tuple[str, str], int] = {}
    for r in rows_lin:
        k = (r["evento"], r["tabela"])
        lidas[k] += 1
        total[k] = int(_f(r.get("arestas_tabela"))) or lidas[k]
    return {f"tabela:{k[1]}" for k, n in total.items() if lidas[k] < n}


def passa_por(g: "Grafo", raiz: str, alvos: set[str]) -> bool:
    """O fluxo abaixo do produtor toca alguma das tabelas (busca nas saídas)."""
    vistos, fila = {raiz}, [raiz]
    while fila:
        n = fila.pop()
        if n in alvos:
            return True
        for c in g.saidas.get(n, {}):
            if c not in vistos:
                vistos.add(c)
                fila.append(c)
    return False


def _horas(v: Any) -> dict[int, int]:
    if not v:
        return {}
    if isinstance(v, dict):
        return {int(k): int(_f(x)) for k, x in v.items()}
    return {int(x["h"] if isinstance(x, dict) else x[0]): int(_f(x["n"] if isinstance(x, dict) else x[1])) for x in v}


def necessidade_aresta(st: dict, th: dict) -> tuple[float, bool]:
    """Necessidade (min) de um consumidor final numa tabela e se ele é esporádico."""
    if st["sessoes"] < int(th["leituras_min"]) or not st.get("p50_min"):
        return float(th["necessidade_esporadica_min"]), True
    return max(1.0, float(st["p50_min"]) * float(th["fator_necessidade"])), False


class Necessidades:
    """Necessidade de cada nó: o mínimo entre os consumidores de todos os caminhos abaixo dele. Guarda o
    caminho até o consumidor que limita e as marcas que baixam a confiança (esporádico, truncado, ramos
    sem consumidor)."""

    def __init__(self, g: Grafo, th: dict):
        self.g, self.th = g, th
        self.prof = int(th["profundidade_max"])
        self.memo: dict[str, dict] = {}

    def de(self, n: str, prof: int = 0, pilha: frozenset = frozenset()) -> dict:
        if n in self.memo:
            return self.memo[n]
        melhor: dict | None = None
        sem, trunc, filhos = 0, False, 0
        for c, st in self.g.saidas.get(n, {}).items():
            if c in pilha:
                continue
            filhos += 1
            if self.g.intermediario(c):
                if prof + 1 >= self.prof:
                    need, esp = necessidade_aresta(st, self.th)
                    cand = {"need": need, "caminho": [c], "aresta": st, "esporadico": esp}
                    trunc = True
                else:
                    r = self.de(c, prof + 1, pilha | {n})
                    trunc = trunc or r["truncado"]
                    sem += r["sem_consumidor"]
                    cand = {**r, "caminho": [c] + r["caminho"]} if r["need"] is not None else None
            elif self.g.nos[c].get("tipo") == "consumidor" or _tipo_no(c) in TIPOS_PRODUTOR:
                need, esp = necessidade_aresta(st, self.th)
                cand = {"need": need, "caminho": [c], "aresta": st, "esporadico": esp}
            else:
                r = self.de(c, prof + 1, pilha | {n})
                trunc = trunc or r["truncado"]
                sem += r["sem_consumidor"]
                cand = {**r, "caminho": [c] + r["caminho"]} if r["need"] is not None else None
            if cand is None:
                continue
            if melhor is None or cand["need"] < melhor["need"]:
                melhor = cand
        if filhos == 0 and _tipo_no(n) == "tabela":
            sem += 1
        out = {"need": None, "caminho": [], "aresta": None, "esporadico": False} if melhor is None else dict(melhor)
        out.update(truncado=trunc, sem_consumidor=sem)
        self.memo[n] = out
        return out


def sugestao(atual: float | None, need: float | None, th: dict, continuo: bool = False, por_dia: float = 0.0) -> float | None:
    """Maior cadência-padrão <= necessidade e mais lenta que a atual (com folga para o jitter). Quem roda em
    rajadas (intervalo curto, poucas execuções por dia) usa também o intervalo médio do dia: a sugestão
    precisa reduzir as execuções por dia."""
    if need is None:
        return None
    media = 1440 / por_dia if por_dia else 0.0
    piso = 0.0 if continuo else max(float(atual or 0), media) * float(th["folga_atual"])
    ok = [float(c) for c in th["cadencias_min"] if float(c) <= need + 1e-9 and float(c) > piso]
    return max(ok) if ok else None


def _ts(v: Any) -> dt.datetime | None:
    if not v:
        return None
    if isinstance(v, dt.datetime):
        return v if v.tzinfo else v.replace(tzinfo=dt.timezone.utc)
    try:
        t = dt.datetime.fromisoformat(str(v).replace("Z", "+00:00").replace(" ", "T"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def ultima_atividade(g: "Grafo", chave: str, r: dict | None) -> dt.datetime | None:
    """Última escrita do produtor na linhagem (vale para job, pipeline, DAG e stream contínuo) ou o início da última
    execução, o que for mais recente."""
    ts = [_ts(st.get("ultima")) for st in g.saidas.get(chave, {}).values()] + [_ts((r or {}).get("ultima_execucao"))]
    ts = [t for t in ts if t]
    return max(ts) if ts else None


def status_no(atual: float | None, need: float | None, sug: float | None) -> str:
    if need is None:
        return "sem_consumidor"
    if sug:
        return "oportunidade"
    if atual is not None and atual >= 1440 * 0.95:
        return "ok"
    return "limitado"


def economia(base_usd: float, dias: int, por_dia: float, novas_dia: float, continuo: bool, horas: float, th: dict,
             fator: float) -> float:
    """Mesma lógica do C06: custo por execução x execuções evitadas (com a partida); no contínuo, custo-hora
    x horas evitadas com triggered/availableNow (cada execução nova dura `minutos_execucao_continuo`)."""
    if base_usd <= 0 or novas_dia <= 0:
        return 0.0
    if continuo:
        horas_dia = (horas / max(dias, 1)) if horas else 24.0
        custo_h = base_usd / max(horas_dia * dias, 1e-9)
        novo = novas_dia * float(th["minutos_execucao_continuo"]) / 60 * custo_h * dias
        return max(0.0, base_usd - min(novo, base_usd))
    return max(0.0, base_usd - simula_frequencia(base_usd / dias, por_dia, novas_dia, fator) * dias)


def _camada(nome: str, cfg: dict) -> str:
    p = cfg.get("padroes") or {}
    for camada, chave in (("raw", "regex_camada_ingestao"), ("silver", "regex_camada_silver"), ("gold", "regex_camada_gold")):
        rx = p.get(chave)
        if rx and re.search(rx, nome):
            return camada
    return ""


def _nome_no(n: dict, nomes: dict) -> str:
    if n.get("tipo") == "tabela":
        return n["nome"]
    if n.get("subtipo") in PRODUTORES:
        return nomes.get(n["id"]) or str(n.get("objeto_id"))
    if n.get("subtipo") == "BI_EXTERNO":
        return f"{n.get('app')} · {n.get('objeto_id')}"
    return str(n.get("objeto_id") or n["id"])


def _primeira_hora(horas: dict[int, int]) -> int | None:
    return min(horas) if horas else None


def _janela(horas: dict[int, int]) -> tuple[int, int] | None:
    if not horas:
        return None
    return min(horas), max(horas)


class C45(Rule):
    id, categoria = "C45", "custo"
    nome = tx("Tempestividade consumida (cadência × leitura)", "Consumed freshness (cadence vs. reads)")
    sql = ["c45_linhagem.sql", "c45_produtores.sql", "c45_consultas.sql"]
    sql_opcional = ("c45_consultas.sql",)
    timeout_s = 600

    def params(self, ctx: Ctx):
        th = ctx.th["C45"]
        return ctx.params(sessao_min=int(th["sessao_min"]), fuso=str(ctx.cfg.get("fuso_horario") or "UTC"),
                          max_arestas=int(th["max_arestas"]), regex_run_name=ctx.cfg["orquestrador_externo"]["regex_run_name"])

    def evaluate(self, ctx: Ctx, rows):
        th = ctx.th["C45"]
        lin = rows.get("c45_linhagem.sql") or []
        g = construir(lin, rows.get("c45_consultas.sql"))
        truncado_sql = len(lin) >= int(th["max_arestas"])
        cortadas = tabelas_cortadas(lin) if truncado_sql else set()
        prods = {f"{r['tipo']}:{r['objeto_id']}": r for r in rows.get("c45_produtores.sql") or []}
        nomes = {k: r.get("nome") for k, r in prods.items() if r.get("nome")}
        nec = Necessidades(g, th)
        fator, razao = ctx.th["C07"]["fator_partida"], ctx.razao_jobs_ap()
        cad = {k: self._cadencia(g, k, prods.get(k)) for k in g.nos if _tipo_no(k) in TIPOS_PRODUTOR}
        # Produtor parado: sem escrita nem execução há `dias_sem_execucao_parado` dias, contados da atividade mais recente
        # vista na linhagem (a data dos dados, não a do relógio). Job desligado no meio da janela não é oportunidade.
        ativ = {k: ultima_atividade(g, k, prods.get(k)) for k in prods if k in g.nos}
        ref = max((t for t in ativ.values() if t), default=None)
        lim_parado = float(th.get("dias_sem_execucao_parado", 7))
        parados: set[str] = set()

        out: list[dict] = []
        resumos: list[dict] = []
        for chave, r in prods.items():
            if chave not in g.nos or str(r["workspace_id"]) not in ctx.workspaces:
                continue
            atual, continuo = cad[chave]
            res = nec.de(chave)
            need = res["need"]
            por_dia = self._por_dia(g, chave, r, continuo)
            sug = sugestao(atual, need, th, continuo, por_dia)
            st = status_no(atual, need, sug)
            ult = ativ.get(chave)
            if ref and ult and (ref - ult).total_seconds() >= lim_parado * 86400:
                sug, st = None, "parado"
                parados.add(chave)
            if atual is not None and not continuo and atual >= 1440 * 0.95:
                continue
            base = _f(r.get("custo_direto_usd")) + _f(r.get("custo_ap_usd")) * razao
            novas = 1440 / sug if sug else 0.0
            econ = economia(base, ctx.dias, por_dia, novas, continuo, _f(r.get("horas")), th, fator) if sug else 0.0
            if st != "parado" and sug and base > 0 and econ <= 0:
                # A cadência que atende não reduz o custo (no contínuo, execuções curtas demais com a partida): fica limitado.
                sug, st, novas = None, "limitado", 0.0
            conf = self._confianca(ctx, th, r, res, bool(cortadas) and passa_por(g, chave, cortadas), continuo, atual)
            resumo = self._resumo(ctx, g, nec, chave, r, atual, continuo, res, sug, st, econ, conf, base, nomes, cad, prods)
            resumo["ultima_atividade"] = ult.isoformat() if ult else None
            if st == "parado":
                resumo["explicacao"] = self._explicacao_parado(ult, atual, continuo)
            resumos.append(resumo)
            if st not in ("oportunidade", "sem_consumidor") or base < float(th["custo_minimo_usd"]):
                continue
            f = self._finding(ctx, th, chave, r, atual, continuo, res, sug, st, econ, conf, base, por_dia, novas, resumo, nomes)
            resumo["finding_id"] = f["id"]
            out.append(f)
        prio = {"oportunidade": 0, "limitado": 1, "sem_consumidor": 2, "ok": 3, "parado": 4}
        ordem = lambda x: (prio.get(x["status"], 9), -x["economia_mensal"], -(x["base_mensal"] or 0))  # noqa: E731
        com = [x for x in resumos if x["finding_id"]]
        resto = sorted((x for x in resumos if not x["finding_id"]), key=ordem)
        fluxos = sorted(com + resto[:max(0, MAX_GRAFOS - len(com))], key=ordem)
        usados = sorted({k for x in fluxos for k in x["ids"]})
        # Leitores de cada tabela na linhagem antes do corte do limite de arestas (o grafo só tem os que couberam).
        lei_lin = {f"tabela:{r['tabela']}": int(_f(r.get("arestas_tabela"))) for r in lin
                   if r.get("evento") == "leitura" and r.get("arestas_tabela")}
        nos = {k: self._detalhe(ctx, g, nec, k, nomes, cad, prods, lei_lin) for k in usados}
        for k in parados & set(nos):
            nos[k].update(status="parado", sugestao_min=None)
        ctx.saidas["C45"] = {
            "fluxos": fluxos,
            "nos": nos,
            "arestas": [[a, b] for a in usados for b in g.saidas.get(a, {}) if b in set(usados)],
            "truncado": truncado_sql,
            "dags": _resumo_dags(prods.values()),
        }
        return out

    # ------------------------------------------------------------------ cadência e volume
    @staticmethod
    def _cadencia(g: Grafo, chave: str, r: dict | None) -> tuple[float | None, bool]:
        """Cadência atual (min) e se é contínuo: job pelo intervalo entre execuções; pipeline e job sem
        execuções pelo intervalo típico entre escritas na linhagem."""
        continuo = bool(r and str(r.get("continuo")).lower() == "true")
        if continuo:
            return None, True
        if r and r.get("intervalo_p50_min") is not None and _f(r.get("execucoes")) >= 2:
            return max(1.0, _f(r["intervalo_p50_min"])), False
        p50s = [st["p50_min"] for st in g.saidas.get(chave, {}).values() if st.get("p50_min")]
        return (min(p50s), False) if p50s else (None, False)

    @staticmethod
    def _por_dia(g: Grafo, chave: str, r: dict, continuo: bool) -> float:
        if continuo:
            return 288.0
        if _f(r.get("execucoes")) and _f(r.get("dias_exec")):
            return _f(r["execucoes"]) / max(_f(r["dias_exec"]), 1)
        sts = list(g.saidas.get(chave, {}).values())
        return max((s["sessoes"] / max(s["dias"], 1) for s in sts), default=0.0)

    @staticmethod
    def _confianca(ctx: Ctx, th: dict, r: dict, res: dict, truncado_sql: bool, continuo: bool, atual: float | None) -> str:
        if res["need"] is None or res["truncado"] or truncado_sql or res["esporadico"] or atual is None and not continuo:
            return "baixa"
        dias = int((res.get("aresta") or {}).get("dias") or 0)
        if dias < int(th["dias_minimos"]):
            return "baixa"
        if res["sem_consumidor"] or continuo or r["tipo"] != "job" or str(r.get("trigger_type") or "").upper() not in ("CRON", "PERIODIC"):
            return "media"
        return "alta"

    # ------------------------------------------------------------------ grafo do fluxo para a aba
    def _fluxo(self, g: Grafo, raiz: str, nos_max: int) -> tuple[list[str], bool]:
        """Fluxo inteiro em volta do produtor: os ancestrais (o que ele lê e quem produz) e tudo o que sai deles,
        para mostrar os outros ramos com outras cadências. Prioriza o que está abaixo do produtor."""
        abaixo, fila = [raiz], [raiz]
        vistos = {raiz}
        while fila:
            n = fila.pop(0)
            for c in g.saidas.get(n, {}):
                if c not in vistos:
                    vistos.add(c); abaixo.append(c); fila.append(c)
        acima, fila = [], [raiz]
        vist_a = {raiz}
        while fila:
            n = fila.pop(0)
            for p in g.entradas.get(n, ()):
                if p not in vist_a:
                    vist_a.add(p); acima.append(p); fila.append(p)
        irmaos, fila = [], list(acima)
        while fila:
            n = fila.pop(0)
            for c in g.saidas.get(n, {}):
                if c not in vistos and c not in vist_a:
                    vistos.add(c); irmaos.append(c); fila.append(c)
        todos = abaixo + acima + irmaos
        return todos[:nos_max], len(todos) > nos_max

    def _detalhe(self, ctx, g, nec, k, nomes, cad, prods, lei_lin: dict[str, int] | None = None) -> dict:
        """Atributos de um nó para o diagrama (iguais em todos os fluxos em que ele aparece)."""
        th = ctx.th["C45"]
        n = g.nos[k]
        tipo = n.get("tipo") or "consumidor"
        if tipo == "produtor" and not g.saidas.get(k):
            tipo = "consumidor"  # job ou pipeline que só lê: consumidor final (a necessidade é o intervalo das leituras dele)
        item = {"id": k, "tipo": tipo, "subtipo": n.get("subtipo"), "nome": _nome_no(n, nomes),
                "workspace_id": n.get("workspace_id")}
        if item["tipo"] == "tabela":
            writers = [w for w in g.entradas.get(k, ()) if _tipo_no(w) in TIPOS_PRODUTOR]
            cads = [cad[w] for w in writers if w in cad]
            cont = any(c[1] for c in cads)
            at = min((c[0] for c in cads if c[0] is not None), default=None)
            if at is None:
                at = min((g.saidas[w][k]["p50_min"] for w in writers if g.saidas[w][k].get("p50_min")), default=None)
            rn = nec.de(k)
            diretos = [s for c, s in g.saidas.get(k, {}).items() if not g.intermediario(c)]
            pd = max((self._por_dia(g, w, prods.get(w) or {}, cont) for w in writers), default=0.0)
            s_t = sugestao(at, rn["need"], th, cont, pd)
            # Quem escreve vai no nó: o escritor pode ficar fora do recorte do diagrama (nos_max) e o cartão não pode dizer
            # "sem job ou pipeline" para uma tabela que tem cadência.
            esc = [{"id": w, "nome": _nome_no(g.nos[w], nomes), "subtipo": g.nos[w].get("subtipo"),
                    "cad_atual_min": cad.get(w, (None, False))[0], "continuo": cad.get(w, (None, False))[1]} for w in writers[:10]]
            item.update(camada=_camada(n["nome"], ctx.cfg), cad_atual_min=at, continuo=cont,
                        consumida_min=min((s["p50_min"] for s in diretos if s.get("p50_min")), default=None),
                        necessaria_min=rn["need"], status=status_no(at, rn["need"], s_t), leitores=len(g.saidas.get(k, {})),
                        leitores_linhagem=max((lei_lin or {}).get(k, 0), len(g.saidas.get(k, {}))), escritores=esc)
        elif item["tipo"] == "produtor":
            at, cont = cad.get(k, (None, False))
            rn = nec.de(k)
            s_p = sugestao(at, rn["need"], th, cont, self._por_dia(g, k, prods.get(k) or {}, cont))
            item.update(cad_atual_min=at, continuo=cont, necessaria_min=rn["need"], sugestao_min=s_p,
                        status=status_no(at, rn["need"], s_p) if g.saidas.get(k) else "ok", objeto_id=n.get("objeto_id"))
        else:
            ents = [(t, g.saidas[t][k]) for t in g.entradas.get(k, ())]
            cands = sorted(((necessidade_aresta(s, th), s) for _, s in ents), key=lambda x: (x[0][0], x[0][1]))
            (need_c, esp), st_c = cands[0] if cands else ((None, False), {})
            horas: dict[int, int] = defaultdict(int)
            for _, s in ents:
                for h, v in (s.get("horas") or {}).items():
                    horas[int(h)] += v
            item.update(consumida_min=st_c.get("p50_min"), p90_min=st_c.get("p90_min"), necessaria_min=need_c, esporadico=esp,
                        sessoes=sum(s["sessoes"] for _, s in ents), dias=max((s["dias"] for _, s in ents), default=0),
                        usuarios=max((s["usuarios"] for _, s in ents), default=0),
                        exemplos_usuarios=sorted({u for _, s in ents for u in s.get("exemplos_usuarios") or []})[:5],
                        ultimas=sorted({str(u) for _, s in ents for u in s.get("ultimas") or []})[-5:],
                        horas=dict(sorted(horas.items())), app=n.get("app"), objeto_id=n.get("objeto_id"), status="ok",
                        tabelas=[g.nos[t]["nome"] for t, _ in ents][:10])
        return item

    def _resumo(self, ctx, g, nec, chave, r, atual, continuo, res, sug, st, econ, conf, base, nomes, cad, prods) -> dict:
        th = ctx.th["C45"]
        ids, parcial = self._fluxo(g, chave, int(th["nos_max"]))
        caminho = [chave] + res["caminho"]
        # O cartão cita o consumidor que limita: o caminho até ele fica no diagrama mesmo quando o fluxo passa de nos_max.
        ids = list(dict.fromkeys(caminho + ids))[:max(int(th["nos_max"]), len(caminho))]
        binding = res["caminho"][-1] if res["caminho"] else None
        bnode = g.nos.get(binding) if binding else None
        bst = res.get("aresta") or {}
        return {
            "chave": fid("C45", ctx.origem, r["workspace_id"], r["tipo"], r["objeto_id"]), "origem": ctx.origem,
            "workspace_id": str(r["workspace_id"]), "workspace_nome": ctx.ws_name(r["workspace_id"]),
            "produtor_tipo": r["tipo"], "produtor_id": str(r["objeto_id"]), "produtor_nome": nomes.get(chave) or f"{r['tipo']} {r['objeto_id']}",
            "raiz": chave, "cad_atual_min": atual, "continuo": continuo, "necessaria_min": res["need"], "sugestao_min": sug,
            "status": st, "economia_mensal": money(econ, ctx.dias, ctx.cfg), "base_mensal": money(base, ctx.dias, ctx.cfg),
            "confianca": conf, "finding_id": None, "parcial": parcial,
            "truncado": res["truncado"], "esporadico": res["esporadico"], "ramos_sem_consumidor": res["sem_consumidor"],
            # Estatística da aresta que limita (a tabela deste fluxo), não a do consumidor em todas as tabelas que ele lê.
            "binding": None if not bnode else {"id": binding, "nome": _nome_no(bnode, nomes), "subtipo": bnode.get("subtipo"),
                                               "consumida_min": bst.get("p50_min"), "p90_min": bst.get("p90_min"),
                                               "horas": bst.get("horas") or {}, "esporadico": res["esporadico"],
                                               "sessoes": bst.get("sessoes"), "dias": bst.get("dias"), "necessaria_min": res["need"],
                                               "tabela": next((g.nos[k]["nome"] for k in reversed(caminho[:-1]) if _tipo_no(k) == "tabela"), None)},
            "caminho": caminho, "caminho_nomes": [_nome_no(g.nos[k], nomes) for k in caminho],
            "explicacao": self._explicacao(atual, continuo, res, sug, st, bnode, nomes, caminho, g),
            "tabelas": sum(1 for k in ids if _tipo_no(k) == "tabela"),
            "consumidores": sum(1 for k in ids if g.nos[k].get("tipo") == "consumidor" or not g.saidas.get(k)),
            "ids": ids,
        }

    @staticmethod
    def _explicacao_parado(ult: dt.datetime | None, atual, continuo) -> dict:
        d = ult.strftime("%d/%m/%Y") if ult else "—"
        at_pt, at_en = cad_txt(atual, "pt-BR", continuo), cad_txt(atual, "en", continuo)
        return tx(f"Sem escrita nem execução desde {d}: o produtor parece desligado (cadência na janela: {at_pt}). "
                  "Não entra como oportunidade; se voltar a rodar, a próxima análise o avalia de novo.",
                  f"No writes or runs since {d}: the producer looks switched off (cadence in the window: {at_en}). "
                  "It is not an opportunity; if it runs again, the next analysis evaluates it.")

    @staticmethod
    def _explicacao(atual, continuo, res, sug, st, bnode, nomes, caminho, g) -> dict:
        if st == "parado":
            return C45._explicacao_parado(None, atual, continuo)
        at_pt, at_en = cad_txt(atual, "pt-BR", continuo), cad_txt(atual, "en", continuo)
        if st == "sem_consumidor":
            return tx(f"Nenhuma tabela gerada por este fluxo tem consumidor conhecido na linhagem. Antes de mudar a cadência ({at_pt}), "
                      "confirme com o dono se há leitura fora do Unity Catalog (o C08 trata a tabela escrita e não lida).",
                      f"No table produced by this flow has a known consumer in lineage. Before changing the cadence ({at_en}), confirm "
                      "with the owner whether something reads outside Unity Catalog (C08 covers tables written and never read).")
        b = _nome_no(bnode, nomes)
        tab = next((g.nos[k]["nome"] for k in reversed(caminho) if _tipo_no(k) == "tabela"), "—")
        tipo_pt = {"DASHBOARD": "o dashboard", "GENIE": "o Genie space", "QUERY": "a query", "NOTEBOOK": "o notebook",
                   "USUARIO": "o usuário", "BI_EXTERNO": "a ferramenta de BI", "JOB": "o job", "PIPELINE": "o pipeline",
                   "ALERTA": "o alerta", "APP": "o app"}.get(bnode.get("subtipo"), "o consumidor")
        tipo_en = {"DASHBOARD": "dashboard", "GENIE": "Genie space", "QUERY": "query", "NOTEBOOK": "notebook", "USUARIO": "user",
                   "BI_EXTERNO": "BI tool", "JOB": "job", "PIPELINE": "pipeline", "ALERTA": "alert", "APP": "app"}.get(bnode.get("subtipo"), "consumer")
        st_b = res.get("aresta") or {}
        p50, p90 = st_b.get("p50_min"), st_b.get("p90_min")
        lei_pt = (f"lê {intervalo_txt(p50)} (p50; p90 {cad_txt(p90)})" if p50 and not res["esporadico"]
                  else "lê poucas vezes no período (esporádico)")
        lei_en = (f"reads {intervalo_txt(p50, 'en')} (p50; p90 {cad_txt(p90, 'en')})" if p50 and not res["esporadico"]
                  else "reads only a few times in the period (sporadic)")
        need_pt, need_en = cad_txt(res["need"]), cad_txt(res["need"], "en")
        if st == "oportunidade":
            return tx(f"Pode ir de {at_pt} para {cad_txt(sug)}: o consumidor mais exigente em todos os caminhos abaixo é {tipo_pt} "
                      f"{b}, na tabela {tab}, que {lei_pt}. Com a nova cadência nenhum consumidor conhecido passa a ver dado mais "
                      f"velho do que o intervalo em que já lê (necessidade: {need_pt}).",
                      f"Can go from {at_en} to {cad_txt(sug, 'en')}: the most demanding consumer across every path below is the "
                      f"{tipo_en} {b}, on table {tab}, which {lei_en}. With the new cadence no known consumer sees data older than "
                      f"the interval at which it already reads (need: {need_en}).")
        return tx(f"Não dá para espaçar mais do que {at_pt}: {tipo_pt} {b} {lei_pt} a tabela {tab}, que depende deste fluxo. "
                  f"Atualizar com menos frequência deixaria esse consumidor vendo dado mais velho do que o intervalo em que ele lê "
                  f"(necessidade: {need_pt}). Os outros ramos podem ter folga: veja os nós em verde.",
                  f"Cannot space out beyond {at_en}: the {tipo_en} {b} {lei_en} table {tab}, which depends on this flow. Updating "
                  f"less often would leave that consumer looking at data older than the interval at which it reads (need: "
                  f"{need_en}). Other branches may have slack: see the green nodes.")

    # ------------------------------------------------------------------ achado
    def _finding(self, ctx, th, chave, r, atual, continuo, res, sug, st, econ, conf, base, por_dia, novas, resumo, nomes) -> dict:
        tipo, oid = r["tipo"], str(r["objeto_id"])
        nome = r.get("nome") or f"{tipo} {oid}"
        tags = _tags(r.get("tags"))
        travas = []
        t = _como_codigo(tags, r.get("deployment_kind"))
        if t:
            travas.append(t)
        if tipo == "dag":
            orq = ctx.cfg["orquestrador_externo"]["nome"] or "orquestrador externo"
            travas.append({"k": "orquestrador_externo", "msg": tx(
                f"Disparado pelo {orq} (SUBMIT_RUN): a cadência muda no agendamento do DAG, fora do Databricks.",
                f"Triggered by {orq} (SUBMIT_RUN): the cadence changes in the DAG schedule, outside Databricks.")})
        if res["sem_consumidor"] and st == "oportunidade":
            travas.append({"k": "ramo_sem_consumidor", "msg": tx(
                f"{res['sem_consumidor']} ramo(s) do fluxo sem consumidor visível na linhagem: alguém pode ler por fora (Delta Sharing, "
                "outra ferramenta) mais rápido que a cadência sugerida. Confirme com o dono antes de mudar; sem ação automática.",
                f"{res['sem_consumidor']} branch(es) of the flow have no consumer visible in lineage: someone may read from outside "
                "(Delta Sharing, another tool) faster than the suggested cadence. Check with the owner before changing; no automatic action.")})
        if conf == "baixa":
            travas.append({"k": "confianca_baixa", "msg": tx(
                "Confiança baixa (consumidor esporádico, ramo sem consumidor conhecido, grafo truncado ou poucos dias de dados): "
                "só passo a passo, depois de validar com os donos dos consumidores.",
                "Low confidence (sporadic consumer, branch without a known consumer, truncated graph or few days of data): step by "
                "step only, after checking with the consumer owners.")})
        agendado = tipo == "job" and not continuo and str(r.get("trigger_type") or "").upper() in ("CRON", "PERIODIC")
        b = resumo["binding"] or {}
        hora = _primeira_hora({int(k): v for k, v in (b.get("horas") or {}).items()})
        janela = _janela({int(k): v for k, v in (b.get("horas") or {}).items()})
        # Ramo sem consumidor visível (Delta Sharing, leitura fora do Unity Catalog) pode ler mais rápido do que a
        # necessidade medida: nesse caso a sugestão fica só no passo a passo, sem ação automática.
        acao = ({"tipo": "ajustar_agendamento", "params": {"atual_min": atual, "novo_min": sug, "necessaria_min": res["need"],
                                                           "hora_primeira_leitura": hora,
                                                           "fuso_hora": str(ctx.cfg.get("fuso_horario") or "UTC")}}
                if agendado and sug and not res["sem_consumidor"] else None)
        at_pt, at_en = cad_txt(atual, "pt-BR", continuo), cad_txt(atual, "en", continuo)
        m = lambda v: fmt_money(money(v, ctx.dias, ctx.cfg), ctx.cfg)  # noqa: E731
        if st == "sem_consumidor":
            titulo = (tx(f"Streaming contínuo sem consumidor conhecido: {nome}", f"Continuous streaming with no known consumer: {nome}")
                      if continuo else tx(f"Atualizado a cada {at_pt} sem consumidor conhecido: {nome}",
                                          f"Updated every {at_en} with no known consumer: {nome}"))
            econ_txt = tx(" A economia fica sem valor até um dono confirmar que ninguém lê fora da linhagem.",
                          " Savings stay unvalued until an owner confirms nobody reads outside lineage.")
            econ = 0.0
        else:
            de_pt = "Streaming contínuo" if continuo else f"Cadência de {at_pt}"
            de_en = "Continuous streaming" if continuo else f"{at_en} cadence"
            titulo = tx(f"{de_pt} → {cad_txt(sug)}, no ritmo em que os consumidores leem: {nome}",
                        f"{de_en} → {cad_txt(sug, 'en')}, at the pace consumers read: {nome}")
            econ_txt = tx(f" Custo do produtor (já descontada a migração do C02): {m(base)}/mês; na nova cadência, ~{m(base - econ)}/mês "
                          f"({por_dia:.0f} → {novas:.0f} execuções por dia{', triggered/availableNow' if continuo else ''}).",
                          f" Producer cost (net of the C02 migration): {m(base)}/month; at the new cadence, ~{m(base - econ)}/month "
                          f"({por_dia:.0f} → {novas:.0f} runs per day{', triggered/availableNow' if continuo else ''}).")
        # A necessidade é o intervalo entre leituras: na nova cadência, o dado pode estar até `sug` minutos mais velho quando
        # for lido. O texto diz isso, em vez de prometer que nada muda para o consumidor.
        idade_txt = (tx(f" Na nova cadência, o dado lido pode ter até {cad_txt(sug)} de idade (hoje, até {at_pt}); confirme com o "
                        f"consumidor que isso basta.",
                        f" At the new cadence, data read may be up to {cad_txt(sug, 'en')} old (today, up to {at_en}); confirm with the "
                        f"consumer that this is enough.") if st == "oportunidade" and sug else tx("", ""))
        if continuo and st == "oportunidade":
            idade_txt = tx(idade_txt["pt-BR"] + f" Sair do contínuo é estimado com {th['minutos_execucao_continuo']} min por execução "
                           f"(premissa): o ganho real depende de quanto o cluster fica ocupado; meça com um piloto.",
                           idade_txt["en"] + f" Leaving continuous is estimated at {th['minutos_execucao_continuo']} min per run "
                           f"(assumption): the real gain depends on how busy the cluster is; measure with a pilot.")
        jan_txt = (tx(f" As leituras do consumidor limitante acontecem entre {janela[0]}h e {janela[1]}h: um agendamento só nessa janela "
                      f"evita ainda mais execuções.", f" The binding consumer reads between {janela[0]}:00 and {janela[1]}:00: a schedule "
                      f"limited to that window avoids even more runs.")
                   if janela and st == "oportunidade" and (janela[1] - janela[0]) <= 16 else tx("", ""))
        sem_txt = (tx(f" {res['sem_consumidor']} ramo(s) abaixo não têm consumidor conhecido e não limitam a cadência.",
                      f" {res['sem_consumidor']} branch(es) below have no known consumer and do not limit the cadence.")
                   if res["sem_consumidor"] else tx("", ""))
        expl = resumo["explicacao"]
        return finding(
            ctx, check_id="C45", categoria="custo", severidade=_sev(money(econ, ctx.dias, ctx.cfg) / float(ctx.cfg["cambio"])) if econ else "baixa",
            ws=r["workspace_id"], objeto_tipo=tipo, objeto_id=oid, objeto_nome=nome, titulo=titulo,
            resumo=tx(expl["pt-BR"] + econ_txt["pt-BR"] + idade_txt["pt-BR"] + jan_txt["pt-BR"] + sem_txt["pt-BR"],
                      expl["en"] + econ_txt["en"] + idade_txt["en"] + jan_txt["en"] + sem_txt["en"]),
            evidencia=[ev("cadencia_atual", tx(at_pt, at_en)), ev("cadencia_necessaria", tx(cad_txt(res["need"]), cad_txt(res["need"], "en"))),
                       ev("cadencia_sugerida", tx(cad_txt(sug), cad_txt(sug, "en"))),
                       ev("consumidor_limitante", f"{b.get('subtipo', '—')} {b.get('nome', '—')}" if b else "—"),
                       ev("intervalo_leitura_p50", round(b["consumida_min"]) if b.get("consumida_min") else "—", "min"),
                       ev("intervalo_leitura_p90", round(b["p90_min"]) if b.get("p90_min") else "—", "min"),
                       ev("execucoes_dia", round(por_dia, 1)), ev("execucoes_dia_sugeridas", round(novas, 1)),
                       ev("tabelas_no_fluxo", resumo["tabelas"]), ev("consumidores_no_fluxo", resumo["consumidores"]),
                       ev("ramos_sem_consumidor", res["sem_consumidor"]),
                       ev("custo_mensal", money(base, ctx.dias, ctx.cfg), ctx.cfg["moeda"])],
            economia_usd_periodo=econ, confianca=conf, amostra=f"{ctx.dias} dias", esforco="baixo" if agendado else "medio",
            acao=acao, recomendacao="ajustar_cadencia", travas=travas, custo_base_usd=base, custo_ref=f"{tipo}:{oid}",
            extra={"chave": resumo["chave"], "cadencia_atual_min": atual, "continuo": continuo, "necessaria_min": res["need"],
                   "sugestao_min": sug, "binding": b, "caminho": resumo["caminho_nomes"], "trigger_type": r.get("trigger_type"),
                   "deployment_kind": r.get("deployment_kind"), "tags": tags, "tipo": tipo, "janela_leitura": janela,
                   "les_demo": str(tags.get("les_demo", "")).lower() == "true", "status": st})


# Alavanca de frequência de outros checks: cadência que a economia deles supõe (C07 e C22 simulam 30 min).
ALVO_FREQUENCIA = {"C07": 30, "C22": 30}


def conciliar(findings: list[dict], fluxos: list[dict]) -> int:
    """C06, C07 e C22 espaçam o mesmo produtor sem olhar os consumidores. Quando o C45 conhece a necessidade dos
    consumidores (confiança média ou alta) e a cadência que o outro check supõe passa dela, aquela economia
    deixaria um consumidor vendo dado mais velho do que o intervalo em que lê: fica zerada, com o motivo, e a
    original vai para extra. Devolve quantos achados mudaram."""
    por = {(x["origem"], f"{x['produtor_tipo']}:{x['produtor_id']}"): x for x in fluxos
           if x.get("necessaria_min") is not None and x.get("confianca") != "baixa"}
    n = 0
    for f in findings:
        if f.get("check_id") not in ("C06", "C07", "C22") or not f.get("economia_mensal"):
            continue
        x = por.get((f.get("origem"), f.get("custo_ref")))
        alvo = (f.get("extra") or {}).get("cadencia_alvo_min") if f["check_id"] == "C06" else ALVO_FREQUENCIA[f["check_id"]]
        if not x or not alvo or float(alvo) <= float(x["necessaria_min"]) + 1e-9:
            continue
        b = x.get("binding") or {}
        need = float(x["necessaria_min"])
        f["extra"] = {**(f.get("extra") or {}), "c45": {"necessaria_min": need, "binding": b.get("nome"), "chave": x["chave"],
                                                        "economia_original": f["economia_mensal"]}}
        f["travas"] = list(f.get("travas") or []) + [{"k": "consumidor_limita", "msg": tx(
            f"O C45 mediu os consumidores: {b.get('subtipo', '')} {b.get('nome', '')} lê a cada ~{cad_txt(need)}. Espaçar para "
            f"{cad_txt(float(alvo))} deixaria esse consumidor vendo dado mais velho: veja a aba Tempestividade.",
            f"C45 measured the consumers: {b.get('subtipo', '')} {b.get('nome', '')} reads every ~{cad_txt(need, 'en')}. Spacing to "
            f"{cad_txt(float(alvo), 'en')} would leave that consumer looking at older data: see the Freshness tab.")}]
        f["resumo"] = {k: v + (f" [C45: a cadência de {cad_txt(float(alvo))} não atende {b.get('nome', '')}, que lê a cada "
                               f"~{cad_txt(need)}; economia desta alavanca zerada.]" if k == "pt-BR" else
                               f" [C45: a {cad_txt(float(alvo), 'en')} cadence does not serve {b.get('nome', '')}, which reads every "
                               f"~{cad_txt(need, 'en')}; savings from this lever set to zero.]") for k, v in (f.get("resumo") or {}).items()}
        f["economia_mensal"], f["economia_mensal_usd"], f["prioridade"] = 0.0, 0.0, 0.0
        n += 1
    return n


RULES_TEMPESTIVIDADE = [C45()]
