"""
Catálogo técnico ("O que roda por trás"): gerado do próprio registro de regras, para mostrar a quem
opera o app exatamente o que cada check consulta, com quais limiares, o que grava e o que pode corrigir.

Nada aqui é escrito à mão por check, exceto o que o código das regras não expõe como dado: as chamadas
de API da camada ao vivo (live.py) e as ações da camada ao vivo e de funções auxiliares.
"""

from __future__ import annotations

import inspect
import os
import re
import statistics
from typing import Any

import actions
import rules
import sources
from rules.engine import MAX_WORKERS, SQL_DIR, render_fontes, tx

RX_SYSTEM = re.compile(r"system\.[a-z_]+\.[a-z_]+")
RX_VERBOSO = re.compile(r"runCommand|commandText|attachNotebook")
RX_CHECK = re.compile(r'check_id="(C\d+)"')
RX_ACAO = re.compile(r'"tipo":\s*"(\w+)"')

# Leituras de configuração pela API do workspace hub (camada ao vivo e conferência do estado atual).
APIS = {
    "clusters": "GET /api/2.1/clusters/list",
    "jobs": "GET /api/2.2/jobs/list?expand_tasks=true",
    "runs": "GET /api/2.2/jobs/runs/list",
    "warehouses": "GET /api/2.0/sql/warehouses",
    "node_types": "GET /api/2.1/clusters/list-node-types",
    "policies": "GET /api/2.0/policies/clusters/list",
    "uc_tables": "GET /api/2.1/unity-catalog/tables/{nome}",
    "uc_schemas": "GET /api/2.1/unity-catalog/schemas/{nome}",
}
APIS_POR_CHECK = {
    "C02": ["jobs", "clusters", "runs", "node_types", "policies"],
    "C03": ["clusters"],
    "C05": ["warehouses"],
    "C14": ["jobs"],
    "C16": ["jobs", "runs", "node_types"],
    "C07": ["uc_tables"],
    "C12": ["uc_schemas"],
}
# Ações que não aparecem no corpo da classe da regra (camada ao vivo e photon_finding).
ACOES_EXTRA = {"C02": ["migrar_job_compute"], "C03": ["definir_auto_termination"], "C16": ["ligar_photon"]}


class _Sistema:
    """Resolve as fontes para o nome da system table (o que a view de fontes lê em produção)."""

    def __getattr__(self, name: str) -> str:
        return sources.SYSTEM[name]


def sql_sistema(nome: str) -> str:
    return render_fontes(nome, _Sistema())


def system_tables(sql: str) -> list[str]:
    return sorted(set(RX_SYSTEM.findall(sql)))


def _fonte_regra(rule) -> str:
    try:
        return inspect.getsource(type(rule))
    except (OSError, TypeError):
        return ""


def duracoes(scans: list[dict], fonte: str | None = None, n: int = 5) -> dict[str, dict]:
    """Duração média (s) de cada check nas últimas `n` análises da fonte."""
    por: dict[str, list[float]] = {}
    sel = [s for s in scans if fonte is None or (s.get("fonte") or "sintetico") == fonte][-n:]
    for s in sel:
        for k, st in (s.get("status") or {}).items():
            if st.get("status", "ok") in ("ok", "sem_acesso", "erro") and st.get("seg") is not None:
                por.setdefault(k.split("·")[0], []).append(float(st["seg"]))
    return {k: {"media_s": round(statistics.fmean(v), 1), "max_s": round(max(v), 1), "analises": len(v)} for k, v in por.items()}


def _tabelas_controle(cfg: dict) -> dict[str, str]:
    c = cfg["catalogo_app"]
    return {"scans": f"{c}.{cfg['schema_app']}.scans", "achados": f"{c}.{cfg['schema_app']}.achados",
            "mudancas": f"{c}.{cfg['schema_app']}.mudancas", "auditoria": f"{c}.{cfg['schema_app']}.auditoria",
            "configuracao": f"{c}.{cfg['schema_controle']}.configuracao", "versao_schema": f"{c}.{cfg['schema_controle']}.versao_schema"}


def checks(cfg: dict, th: dict, scans: list[dict], fonte: str | None) -> list[dict]:
    durs = duracoes(scans, fonte)
    ctl = _tabelas_controle(cfg)
    desligados = cfg.get("checks_desligados") or {}
    out = []
    for r in rules.ALL_RULES:
        src = _fonte_regra(r)
        emite = sorted(set(RX_CHECK.findall(src)) | {r.id})
        arquivos = []
        for nome in r.sql:
            sql = sql_sistema(nome)
            with open(os.path.join(SQL_DIR, nome), encoding="utf-8") as f:
                modelo = f.read()
            arquivos.append({"nome": nome, "sql": sql, "modelo": modelo, "system_tables": system_tables(sql),
                             "usa_custo": "{{ custo }}" in modelo})
        tipos = sorted(set(RX_ACAO.findall(src)) | set(ACOES_EXTRA.get(r.id, [])))
        acoes = [{"tipo": t, "titulo": a.titulo, "risco": a.risco, "objetos": list(a.objetos),
                  "automatico_ligado": (cfg["modo_automatico"].get("global") == "ligado"
                                        and cfg["modo_automatico"].get("por_acao", {}).get(t) == "ligado")}
                 for t in tipos if (a := actions.CATALOGO.get(t))]
        limiares = {k: th[k] for k in emite if isinstance(th.get(k), dict)}
        grava = [ctl["scans"], ctl["achados"]] + ([ctl["mudancas"], ctl["auditoria"]] if acoes else [])
        out.append({
            "id": r.id, "nome": r.nome, "categoria": r.categoria, "emite": emite, "arquivos": arquivos,
            "system_tables": sorted({t for a in arquivos for t in a["system_tables"]}),
            "apis": [APIS[a] for a in APIS_POR_CHECK.get(r.id, [])],
            "limiares": limiares, "grava": grava, "acoes": acoes,
            "audit_verboso": any(RX_VERBOSO.search(a["modelo"]) for a in arquivos),
            "informativo": bool(getattr(r, "informativo", False)), "timeout_s": r.timeout_s,
            "desligado_em": sorted(o for o, ids in desligados.items() if r.id in (ids or [])),
            "duracao": durs.get(r.id),
        })
    return out


def jobs_app(cfg: dict) -> list[str]:
    """Jobs do bundle do app (por nome). Em demo, o de regeneração dos sintéticos, se a instalação não disser outro."""
    return list(cfg.get("jobs_app") or (["les-demo-regenerar-sintetico"] if cfg["modo"] == "demo" else []))


def componentes(cfg: dict, reader_identity: str, executor_id: str, executor_ok: bool, tracing_estado: dict) -> list[dict]:
    ctl = _tabelas_controle(cfg)
    jobs = jobs_app(cfg)
    return [
        {"id": "app", "nome": tx("Databricks App", "Databricks App"), "valor": cfg.get("app_nome") or "lakehouse-efficiency-studio",
         "detalhe": tx("FastAPI + React; roda as análises em threads e serve a interface.",
                       "FastAPI + React; runs scans in threads and serves the UI.")},
        {"id": "warehouse", "nome": tx("SQL Warehouse", "SQL Warehouse"), "valor": cfg.get("warehouse_id") or "—",
         "detalhe": tx(f"Todas as consultas às system tables, até {MAX_WORKERS} ao mesmo tempo por análise.",
                       f"All system table queries, up to {MAX_WORKERS} at a time per scan.")},
        {"id": "sp_leitor", "nome": tx("SP leitor (identidade do app)", "Read SP (app identity)"), "valor": reader_identity,
         "detalhe": tx("Lê as views de fontes, a configuração pela API e grava snapshots e auditoria no schema do app.",
                       "Reads the source views and configuration via API, and writes snapshots and audit to the app schema.")},
        {"id": "sp_executor", "nome": tx("SP executor", "Executor SP"),
         "valor": f"{cfg['executor'].get('nome')} · {executor_id or '—'}",
         "detalhe": tx("Só aplica correções aprovadas, nos workspaces configurados." if executor_ok else
                       "Não configurado: sem correção automática.",
                       "Only applies approved fixes in the configured workspaces." if executor_ok else
                       "Not configured: no automatic fixes.")},
        {"id": "ia", "nome": tx("Endpoint de IA", "AI endpoint"), "valor": cfg.get("llm_endpoint") or "—",
         "detalhe": tx("Explicações e guias com só metadados do achado.", "Explanations and guides with finding metadata only.")},
        {"id": "delta", "nome": tx("Tabelas Delta de controle", "Delta control tables"), "valor": ", ".join(ctl.values()),
         "detalhe": tx("Análises, achados, mudanças (append-only), auditoria e ajustes do admin.",
                       "Scans, findings, changes (append-only), audit and admin settings.")},
        {"id": "job", "nome": tx("Job diário", "Daily job"), "valor": ", ".join(jobs) or "—",
         "detalhe": tx("Jobs do bundle do app (serverless)." if jobs else "Nenhum job do app nesta instalação.",
                       "App bundle jobs (serverless)." if jobs else "No app job in this installation.")},
        {"id": "tracing", "nome": tx("MLflow Tracing", "MLflow Tracing"), "valor": tracing_estado.get("experimento") or "—",
         "detalhe": tx("Traces das chamadas de IA." if tracing_estado.get("ativo") else "Desligado (sem experimento ou sem mlflow).",
                       "Traces of AI calls." if tracing_estado.get("ativo") else "Off (no experiment or no mlflow).")},
    ]


def catalogo(cfg: dict, th: dict, scans: list[dict], fonte: str | None, reader_identity: str, executor_id: str,
             executor_ok: bool, tracing_estado: dict) -> dict[str, Any]:
    cs = checks(cfg, th, scans, fonte)
    return {"checks": cs, "componentes": componentes(cfg, reader_identity, executor_id, executor_ok, tracing_estado),
            "system_tables": sorted({t for c in cs for t in c["system_tables"]}),
            "schema_fontes": ", ".join(f"{cfg['catalogo_app']}.{sources.schema_de(cfg, o)}" for o in sources.origens(cfg, fonte)),
            "sintetico": "sintetico" in sources.origens(cfg, fonte),
            "paralelismo": MAX_WORKERS, "fonte": fonte}
