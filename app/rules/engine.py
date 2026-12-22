"""
Motor de regras: SQL acha, Python decide e precifica (design, seção 7.1).

Cada regra renderiza o SQL de rules/sql/ sobre a camada de fontes, recebe as linhas e devolve
achados no formato comum (abaixo). Os textos saem em pt-BR e en; a interface escolhe.
"""

from __future__ import annotations

import concurrent.futures as cf
import hashlib
import os
import re
import time
from typing import Any, Callable, Protocol

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from sources import Sources

SQL_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sql")
_env = Environment(loader=FileSystemLoader(SQL_DIR), undefined=StrictUndefined, autoescape=False)
_WS = re.compile(r"^\d{1,20}$")

PESO_ESFORCO = {"trivial": 1, "baixo": 2, "medio": 4, "alto": 8}
MAX_WORKERS = 6  # consultas simultâneas por análise (o progresso simula a mesma fila)
LANGS = ("pt-BR", "en")


class SqlRunner(Protocol):
    def sql(self, statement: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]: ...


def render_fontes(name: str, s: Any) -> str:
    """SQL de rules/sql/ sobre um objeto de fontes, com os trechos compartilhados (custo, submit)."""
    trechos = {k: _env.get_template(f"_{k}.sql").render(s=s) for k in ("custo", "submit", "streaming")}
    return _env.get_template(name).render(s=s, **trechos)


def render(name: str, cfg: dict, origem: str = "sintetico") -> str:
    return render_fontes(name, Sources(cfg, origem))


def validate_workspaces(ws: list[str]) -> list[str]:
    out = [str(w).strip() for w in ws if str(w).strip()]
    bad = [w for w in out if not _WS.match(w)]
    if bad or not out:
        raise ValueError(f"IDs de workspace inválidos: {bad or 'nenhum'}")
    return out


def money(usd_periodo: float | None, dias: int, cfg: dict) -> float:
    """Custo do período em USD de lista -> valor mensal na moeda, com desconto e câmbio."""
    if not usd_periodo:
        return 0.0
    return round(float(usd_periodo) * 30 / max(dias, 1) * (1 - float(cfg["desconto"])) * float(cfg["cambio"]), 2)


VIEW_DESATUALIZADA = re.compile(r"DATATYPE_MISMATCH\.CAST_WITHOUT_SUGGESTION|INCOMPATIBLE_VIEW_SCHEMA_CHANGE|"
                                r"CANNOT_UP_CAST_DATATYPE")


def dica_views(msg: str) -> str:
    """Erro de view da camada de fontes que parou de ler depois de uma mudança nas system tables: diz o que rodar."""
    if VIEW_DESATUALIZADA.search(msg or ""):
        return ("As views da camada de fontes ficaram desatualizadas (a Databricks mudou uma system table). Rode "
                "`python install/prereqs.py --profile <perfil> --pos-deploy` para recriá-las. Detalhe: " + msg)
    return msg


def fid(*parts: Any) -> str:
    return hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()[:16]


def tx(pt: str, en: str) -> dict[str, str]:
    return {"pt-BR": pt, "en": en}


def rx(padrao: str | None) -> str:
    """Padrão de nome da instalação para RLIKE. Vazio vira '^$', que não casa com nenhum nome
    não vazio: o recorte fica desligado em vez de casar com tudo."""
    return padrao or "^$"


def fmt_money(v: float, cfg: dict) -> str:
    return f"{cfg['moeda']} {v:,.0f}".replace(",", ".") if cfg["moeda"] in ("BRL", "EUR") else f"{cfg['moeda']} {v:,.0f}"


class Ctx:
    """Contexto de uma análise."""

    def __init__(self, cfg: dict, th: dict, adapter, workspaces: dict[str, dict], dias: int, origem: str = "sintetico"):
        self.cfg, self.th, self.adapter, self.dias, self.origem = cfg, th, adapter, dias, origem
        self.workspaces = workspaces  # id -> {workspace_name, workspace_url}
        self.precos: dict[str, float] = {}
        # Tier da conta (PREMIUM, ENTERPRISE...): prefixo dos SKUs no billing; o app detecta na fonte real.
        self.tier: str = str(cfg.get("tier") or "PREMIUM").upper()
        # Custo de VM por cluster no período (system.billing.cloud_infra_cost), quando a conta tiver.
        self.vm_cluster: dict[str, float] = {}
        # Propósito de cada workspace (C39): {ws: {"proposito", "fonte", ...}}, resolvido antes dos checks.
        self.propositos: dict[str, dict] = {}
        # Saídas de uma regra além dos achados (ex.: grafos do C45 para a aba Tempestividade).
        self.saidas: dict[str, Any] = {}

    def proposito(self, ws: str) -> str:
        return (self.propositos.get(str(ws)) or {}).get("proposito") or "desconhecido"

    def ws_name(self, ws: str) -> str:
        return (self.workspaces.get(str(ws)) or {}).get("workspace_name") or str(ws)

    def ws_url(self, ws: str) -> str:
        return (self.workspaces.get(str(ws)) or {}).get("workspace_url") or ""

    def params(self, **extra: Any) -> dict[str, Any]:
        p: dict[str, Any] = {"dias": self.dias, "workspaces": ",".join(self.workspaces)}
        p.update(extra)
        return p

    def preco(self, trecho: str, padrao: float) -> float:
        """Menor preço de lista por DBU entre os SKUs do tier da conta que contêm o trecho."""
        v = [p for s, p in self.precos.items() if trecho in s.upper() and s.upper().startswith(self.tier) and p]
        return min(v) if v else padrao

    def nuvem(self, usd: float) -> float:
        """Custo da nuvem (VM, storage) na base que money() espera. money() aplica o desconto da Databricks, que não
        vale para a fatura do Google/AWS/Azure: aqui o valor sobe na mesma proporção e o desconto se anula."""
        d = float(self.cfg.get("desconto") or 0)
        return usd / (1 - d) if 0 < d < 1 else usd

    def vm_usd(self, cluster_id: str, node_type: str | None, horas: float, nos: float) -> tuple[float, str]:
        """Custo de VM do cluster no período: medido (cloud_infra_cost) ou preço do adaptador × horas × nós, já na base
        de money() (sem o desconto da Databricks, ver nuvem())."""
        if cluster_id in self.vm_cluster:
            return self.nuvem(self.vm_cluster[cluster_id]), "cloud_infra_cost"
        p = self.adapter.preco_vm(node_type or "", self.cfg.get("regiao", ""))
        return (self.nuvem((p or 0.0) * horas * nos), "preco_vm" if p else "sem_preco")

    def razao_jobs_ap(self) -> float:
        """Preço de Jobs compute classic ÷ All-Purpose classic, do mesmo tier, em list_prices. Sem o Jobs Light: é outro
        produto (mais barato e limitado), e no mínimo puxaria a razão para baixo (0,13/0,65 = 0,20 no lugar de 0,31)."""
        ad = self.adapter
        jobs = [p for s, p in self.precos.items() if ad.classifica_sku(s) == "jobs" and not ad.is_serverless_sku(s)
                and s.upper().startswith(self.tier) and "PHOTON" not in s.upper() and "LIGHT" not in s.upper()]
        ap = [p for s, p in self.precos.items() if ad.classifica_sku(s) == "all-purpose" and not ad.is_serverless_sku(s)
              and s.upper().startswith(self.tier) and "PHOTON" not in s.upper()]
        if not jobs or not ap:
            return 0.3
        return min(jobs) / min(ap) if min(ap) else 0.3


def finding(ctx: Ctx, *, check_id: str, categoria: str, severidade: str, ws: str, objeto_tipo: str,
            objeto_id: str, objeto_nome: str, titulo: dict, resumo: dict, evidencia: list[dict],
            economia_usd_periodo: float = 0.0, confianca: str = "media", amostra: str = "",
            esforco: str = "baixo", acao: dict | None = None, recomendacao: str = "",
            travas: list[dict] | None = None, extra: dict | None = None, custo_base_usd: float | None = None,
            custo_ref: str | None = None, area: str | None = None) -> dict:
    econ = money(economia_usd_periodo, ctx.dias, ctx.cfg)
    proposito = ctx.proposito(ws)
    base_sev, severidade = severidade, sev_proposito(ctx, check_id, proposito, severidade)
    if severidade != base_sev:
        extra = {**(extra or {}), "severidade_base": base_sev}
    tags = (extra or {}).get("tags")
    area = area or (tags.get(ctx.cfg["tag_chargeback"]["chave"]) if isinstance(tags, dict) else None) or None
    return {
        "id": fid(check_id, ws, objeto_tipo, objeto_id),
        "check_id": check_id, "categoria": categoria, "severidade": severidade,
        "workspace_id": str(ws), "workspace_nome": ctx.ws_name(ws), "workspace_url": ctx.ws_url(ws),
        "workspace_proposito": None if proposito == "desconhecido" else proposito,
        "objeto_tipo": objeto_tipo, "objeto_id": str(objeto_id), "objeto_nome": objeto_nome or str(objeto_id),
        "titulo": titulo, "resumo": resumo, "evidencia": evidencia,
        "economia_mensal": econ, "economia_mensal_usd": round(econ / float(ctx.cfg["cambio"]), 2),
        "confianca": confianca, "amostra": amostra, "esforco": esforco,
        "prioridade": round(econ / PESO_ESFORCO.get(esforco, 4), 2),
        "acao": acao, "recomendacao": recomendacao, "travas": travas or [],
        "link": ctx.adapter.link_objeto(ctx.ws_url(ws), objeto_tipo, str(objeto_id)),
        "extra": extra or {}, "origem": ctx.origem, "status": "aberto",
        # Cascata (visão geral): custo mensal do objeto que carrega o custo e a chave desse objeto.
        "custo_base_mensal": money(custo_base_usd, ctx.dias, ctx.cfg) if custo_base_usd else None,
        "custo_ref": custo_ref or f"{objeto_tipo}:{objeto_id}",
        "area": area,
    }


NIVEIS_SEV = ("baixa", "media", "alta")


def sev_proposito(ctx: Ctx, check_id: str, proposito: str, sev: str) -> str:
    """Severidade calibrada pelo propósito do workspace (C39): sobe ou desce níveis pelo ajuste dos limiares."""
    passo = int(((ctx.th.get("C39") or {}).get("ajuste_severidade") or {}).get(proposito, {}).get(check_id, 0) or 0)
    if not passo or sev not in NIVEIS_SEV:
        return sev
    return NIVEIS_SEV[max(0, min(len(NIVEIS_SEV) - 1, NIVEIS_SEV.index(sev) + passo))]


def ev(k: str, v: Any, u: str = "") -> dict:
    return {"k": k, "v": v, "u": u}


class Rule:
    id: str = ""
    categoria: str = ""
    nome: dict[str, str] = {}
    sql: list[str] = []
    timeout_s: int | None = None  # limite por consulta acima do padrão do leitor (fontes que cobrem o metastore)
    # Consultas que dependem de fonte que pode faltar na conta: se falharem, a regra roda sem elas
    # (linhas vazias) e o motivo fica em rows["_faltando"], para a confiança cair em vez de o check parar.
    sql_opcional: tuple[str, ...] = ()

    def params(self, ctx: Ctx) -> dict[str, Any]:
        return ctx.params()

    def evaluate(self, ctx: Ctx, rows: dict[str, list[dict]]) -> list[dict]:
        raise NotImplementedError

    def run(self, runner: SqlRunner, ctx: Ctx) -> tuple[list[dict], dict[str, list[dict]]]:
        kw = {"timeout_s": self.timeout_s} if self.timeout_s else {}
        rows: dict[str, list[dict]] = {}
        for name in self.sql:
            try:
                rows[name] = runner.sql(render(name, ctx.cfg, ctx.origem), self.params(ctx), **kw)
            except Exception as e:  # noqa: BLE001
                if name not in self.sql_opcional:
                    raise
                rows[name] = []
                rows.setdefault("_faltando", []).append({"sql": name, "erro": getattr(e, "message", str(e))[:200]})
        return self.evaluate(ctx, rows), rows


def precos_reais(runner: SqlRunner, ctx: Ctx) -> dict:
    """Preço do contrato e custo de VM medidos, quando a conta tiver: o desconto efetivo do contrato
    (account_prices) substitui o parâmetro `desconto` e o custo de VM por cluster (cloud_infra_cost)
    substitui a estimativa do adaptador. Sem as tabelas ou sem linhas, ficam os parâmetros."""
    st = {"status": "ok", "achados": 0, "seg": 0.0, "categoria": "configuracao",
          "nome": tx("Preços do contrato e custo de VM", "Contract prices and VM cost"),
          "desconto": float(ctx.cfg["desconto"]), "fonte_desconto": "parametro", "fonte_vm": "preco_vm"}
    t = time.time()
    try:
        r = (runner.sql(render("precos_conta.sql", ctx.cfg, ctx.origem), ctx.params()) or [{}])[0]
        coberta, contrato = float(r.get("lista_coberta_usd") or 0), float(r.get("contrato_usd") or 0)
        if int(float(r.get("linhas_contrato") or 0)) and coberta > 0:
            desconto = min(max(1 - contrato / coberta, 0.0), 0.99)
            ctx.cfg = {**ctx.cfg, "desconto": round(desconto, 4)}
            st.update(desconto=round(desconto, 4), fonte_desconto="account_prices",
                      cobertura=round(coberta / float(r.get("lista_usd") or coberta), 3))
    except Exception as e:  # noqa: BLE001 - tabela ausente ou sem permissão: fica o parâmetro
        st["erro_desconto"] = getattr(e, "message", str(e))[:200]
    try:
        vm = {str(x["cluster_id"]): float(x["custo_usd"] or 0)
              for x in runner.sql(render("vm_cluster.sql", ctx.cfg, ctx.origem), ctx.params())}
        if vm:
            ctx.vm_cluster = vm
            st.update(fonte_vm="cloud_infra_cost", clusters_vm=len(vm))
    except Exception as e:  # noqa: BLE001
        st["erro_vm"] = getattr(e, "message", str(e))[:200]
    st["seg"] = round(time.time() - t, 1)
    return st


def run_rules(runner: SqlRunner, ctx: Ctx, rules: list[Rule],
              on_progress: Callable[[str], None] | None = None,
              on_check: Callable[[str, int, int, float], None] | None = None) -> dict[str, Any]:
    """Roda as regras em paralelo. on_check(cid, idx, total, seg) é chamado quando cada check termina
    (idx = quantos já terminaram), na ordem de conclusão; o resultado sai na ordem das regras."""
    t0 = time.time()
    try:
        ctx.precos = {r["sku_name"]: float(r["preco_usd"] or 0)
                      for r in runner.sql(render("precos.sql", ctx.cfg, ctx.origem), {"cloud": ctx.adapter.cloud})}
    except Exception:  # noqa: BLE001 - sem preços, as razões usam o padrão conservador
        ctx.precos = {}
    status: dict[str, dict] = {"PRECOS": precos_reais(runner, ctx)}
    findings: list[dict] = []
    raw: dict[str, dict[str, list[dict]]] = {}
    done = [0]

    desligados = set((ctx.cfg.get("checks_desligados") or {}).get(ctx.origem) or [])

    def one(rule: Rule):
        t = time.time()
        if rule.id in desligados:
            return rule, [], {}, {"status": "desligado", "achados": 0, "seg": 0.0}
        try:
            f, rows = rule.run(runner, ctx)
            st = {"status": "ok", "achados": len(f), "seg": round(time.time() - t, 1)}
            if rows.get("_faltando"):
                st["parcial"] = [x["sql"] for x in rows["_faltando"]]
                st["erro"] = "; ".join(f"{x['sql']}: {x['erro']}" for x in rows["_faltando"])[:400]
            if getattr(rule, "informativo", False):
                st["linhas"] = sum(len(v) for v in rows.values())
            return rule, f, rows, st
        except Exception as e:  # noqa: BLE001 - um check sem acesso não derruba a análise
            msg = dica_views(getattr(e, "message", str(e)))
            st = "sem_acesso" if re.search(r"(?i)permission|not found|does not exist|TABLE_OR_VIEW_NOT_FOUND|"
                                           r"UNRESOLVED_COLUMN|INSUFFICIENT", msg) else "erro"
            return rule, [], {}, {"status": st, "achados": 0, "erro": msg[:400], "seg": round(time.time() - t, 1)}

    resultados: dict[int, tuple] = {}

    def concluido(i: int, res: tuple) -> None:
        resultados[i] = res
        done[0] += 1
        if on_progress:
            on_progress(f"{done[0]}/{len(rules)}")
        if on_check:
            try:
                on_check(res[0].id, done[0], len(rules), float(res[3].get("seg") or 0))
            except Exception:  # noqa: BLE001 - progresso nunca derruba a análise
                pass

    # Regras de configuração (C39, propósito do workspace) rodam antes: as outras usam o resultado.
    for i, rule in enumerate(rules):
        if getattr(rule, "antes", False):
            concluido(i, one(rule))
    with cf.ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        futuros = {pool.submit(one, rule): i for i, rule in enumerate(rules) if i not in resultados}
        for fut in cf.as_completed(futuros):
            concluido(futuros[fut], fut.result())
    for i in range(len(rules)):
        rule, f, rows, st = resultados[i]
        status[rule.id] = {**st, "nome": rule.nome, "categoria": rule.categoria}
        findings.extend(f)
        raw[rule.id] = rows
    findings.sort(key=lambda x: (-x["prioridade"], -x["economia_mensal"]))
    return {"status": status, "findings": findings, "raw": raw, "elapsed_s": round(time.time() - t0, 1)}
