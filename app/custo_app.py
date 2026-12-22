"""
Custo de rodar o próprio app: o que ele custou (medido nas system tables reais) e quanto custaria
analisar o ambiente inteiro (projeção).

Medido: compute do app (Apps), a parte do SQL Warehouse proporcional ao tempo de tarefa das consultas do
SP do app, as chamadas de IA do SP do app ao endpoint configurado, os jobs do bundle e o tamanho das
tabelas de controle. Projeção: o volume de cada workspace (billing, auditoria, consultas, linhagem, jobs e
clusters) e a duração dos checks nas análises anteriores dão a duração de uma análise; com o tamanho do
warehouse (DBU/h) e o preço do contrato ou de lista com desconto, sai o custo por análise e por cenário.
O cálculo é puro (`calcular`); `coletar` só roda as consultas, sempre só leitura.
"""

from __future__ import annotations

import datetime as dt
import statistics
from typing import Any, Callable

import catalogo
import progresso
import rules
import sources

# DBU/h por tamanho de SQL warehouse (o mesmo em serverless, pro e classic) e por tamanho do compute de Apps.
DBU_H_WAREHOUSE = {"2X_SMALL": 4, "X_SMALL": 6, "SMALL": 12, "MEDIUM": 24, "LARGE": 40, "X_LARGE": 80,
                   "2X_LARGE": 144, "3X_LARGE": 272, "4X_LARGE": 528}
DBU_H_APP = {"MEDIUM": 0.5, "LARGE": 1.0}

PREMISSAS: dict[str, Any] = {
    "expoente_volume": 0.5,           # duração ∝ (volume / volume da análise de referência) ^ expoente
    "analises_mes": {"diaria": 30, "semanal": 4.35, "sob_demanda": 8},
    "horas_mes_ligado": 730,          # app ligado o mês inteiro
    "horas_mes_expediente": 220,      # 22 dias × 10 h: app parado fora do uso
    "cauda_auto_stop": True,          # cada análise isolada paga também o auto-stop do warehouse
    "tokens_entrada": 3000, "tokens_saida": 1200,          # por explicação ou guia (só sem billing de IA)
    "dbu_por_milhao_entrada": 42.86, "dbu_por_milhao_saida": 214.29,
    "auto_stop_recomendado_min": 5,
}
TAMANHO_RECOMENDADO = "SMALL"
_ORDEM_TAMANHO = list(DBU_H_WAREHOUSE)


def _f(v: Any) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _tam(v: Any) -> str:
    return str(v or "").upper().replace("-", "_").replace(" ", "_")


def _data(v: Any) -> dt.date | None:
    try:
        return dt.date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


class Precos:
    """Converte USD de lista (e de contrato, quando houver) para a moeda da instalação."""

    def __init__(self, cfg: dict, medido: list[dict]):
        lista = sum(_f(r.get("usd_lista")) for r in medido if int(_f(r.get("linhas_contrato"))))
        contrato = sum(_f(r.get("usd_contrato")) for r in medido if int(_f(r.get("linhas_contrato"))))
        if lista > 0 and contrato > 0:
            self.desconto, self.fonte = round(min(max(1 - contrato / lista, 0.0), 0.99), 4), "account_prices"
        else:
            self.desconto, self.fonte = float(cfg["desconto"]), "parametro"
        self.cambio = float(cfg["cambio"])

    def moeda(self, usd_lista: float, usd_contrato: float | None = None) -> float:
        usd = usd_contrato if usd_contrato and self.fonte == "account_prices" else usd_lista * (1 - self.desconto)
        return round(usd * self.cambio, 4)

    def dbu(self, preco_lista: float, preco_contrato: float | None) -> float:
        """Preço de um DBU na moeda, já com contrato ou desconto."""
        return self.moeda(preco_lista, preco_contrato)


def _preco_sku(precos: list[dict], sku: str | None, trecho: str, tier: str) -> tuple[float, float | None, str | None]:
    por = {r["chave"]: (_f(r.get("valor")), r.get("valor2")) for r in precos if r.get("tipo") == "preco"}
    if sku and sku in por:
        return por[sku][0], por[sku][1], sku
    cand = sorted((p, s) for s, (p, _) in por.items() if trecho in s and s.startswith(tier) and p)
    if not cand:
        cand = sorted((p, s) for s, (p, _) in por.items() if trecho in s and p)
    if not cand:
        return 0.0, None, None
    p, s = cand[0]
    return p, por[s][1], s


def medir(cfg: dict, pr: Precos, medido: list[dict], consultas: dict | None, tabelas: list[dict], dias: int,
          n_analises: int, n_chamadas_ia: int, preco_ia_dbu: float) -> dict:
    por: dict[str, dict] = {}
    for r in medido:
        c = por.setdefault(r["componente"], {"dbu": 0.0, "valor": 0.0, "horas": 0, "skus": [], "primeiro": None, "ultimo": None})
        c["dbu"] += _f(r.get("quantidade"))
        c["valor"] += pr.moeda(_f(r.get("usd_lista")), _f(r.get("usd_contrato")) or None)
        c["horas"] += int(_f(r.get("horas_com_uso")))
        c["skus"].append(r["sku_name"])
        for k, f in (("primeiro", min), ("ultimo", max)):
            d = _data(r.get(f"{k}_dia"))
            if d:
                c[k] = d if c[k] is None else f(c[k], d)
        if r.get("tamanho_app"):
            c["tamanho"] = r["tamanho_app"]
    app = por.get("app") or {}
    wh = por.get("warehouse") or {}
    q = consultas or {}
    parcela = _f(q.get("task_s_app")) / _f(q.get("task_s_total")) if _f(q.get("task_s_total")) else 0.0
    wh_app = wh.get("valor", 0.0) * parcela
    ia = por.get("ia")
    if ia:
        ia_out = {"dbu": round(ia["dbu"], 3), "valor": round(ia["valor"], 2), "fonte": "billing"}
    else:
        p = PREMISSAS
        dbu = n_chamadas_ia * (p["tokens_entrada"] * p["dbu_por_milhao_entrada"] + p["tokens_saida"] * p["dbu_por_milhao_saida"]) / 1e6
        ia_out = {"dbu": round(dbu, 3), "valor": round(dbu * preco_ia_dbu, 2), "fonte": "estimativa", "chamadas": n_chamadas_ia}
    jobs = por.get("jobs") or {}
    # Dias em que o app existiu dentro do período (instalação recente): base do mês equivalente.
    primeiro, ultimo = app.get("primeiro"), app.get("ultimo")
    dias_obs = min(dias, (ultimo - primeiro).days + 1) if primeiro and ultimo else dias
    total = app.get("valor", 0.0) + wh_app + ia_out["valor"] + jobs.get("valor", 0.0)
    return {
        "dias": dias, "dias_observados": dias_obs, "desde": primeiro.isoformat() if primeiro else None,
        "app": {"dbu": round(app.get("dbu", 0.0), 3), "valor": round(app.get("valor", 0.0), 2), "horas": app.get("horas", 0),
                "dbu_h": round(app["dbu"] / app["horas"], 3) if app.get("horas") else None, "tamanho": app.get("tamanho"),
                "sku": (app.get("skus") or [None])[0]},
        "warehouse": {"valor_total": round(wh.get("valor", 0.0), 2), "dbu_total": round(wh.get("dbu", 0.0), 2),
                      "parcela": round(parcela, 4), "valor_app": round(wh_app, 2), "sku": (wh.get("skus") or [None])[0],
                      "consultas_app": int(_f(q.get("consultas_app"))), "consultas_total": int(_f(q.get("consultas_total"))),
                      "task_s_app": round(_f(q.get("task_s_app")), 1), "task_s_total": round(_f(q.get("task_s_total")), 1),
                      "dur_s_app": round(_f(q.get("dur_s_app")), 1), "bytes_app": int(_f(q.get("bytes_app"))),
                      "consultas_outros": int(_f(q.get("consultas_outros"))), "task_s_outros": round(_f(q.get("task_s_outros")), 1),
                      "medido": consultas is not None},
        "ia": ia_out,
        "jobs": {"dbu": round(jobs.get("dbu", 0.0), 3), "valor": round(jobs.get("valor", 0.0), 2)},
        "tabelas": {"bytes": int(sum(_f(t.get("bytes")) for t in tabelas)), "por_tabela": tabelas},
        "total_periodo": round(total, 2), "mensal_equivalente": round(total * 30 / max(dias_obs, 1), 2),
        "analises_periodo": n_analises,
        "por_analise": round(wh_app / n_analises, 2) if n_analises else None,
        "bytes_por_analise": int(_f(q.get("bytes_app")) / n_analises) if n_analises else None,
    }


def _volume(r: dict) -> float:
    return sum(_f(r.get(k)) for k in ("billing", "audit", "consultas", "linhagem", "jobs", "clusters"))


def projetar(cfg: dict, pr: Precos, volumes: list[dict], hist: dict, ws_ref: list[str], origem: str, ws_hub: str | None,
             nomes: dict[str, str], wh: dict, preco_sql_dbu: float, check_ids: list[str], desligados: list[str]) -> dict:
    vol = {str(r["workspace_id"]): _volume(r) for r in volumes}
    durs = [0.0 if c in desligados else (hist.get("checks") or {}).get((c, origem), progresso.SEG_PADRAO) for c in check_ids]
    d_ref = progresso.makespan(durs) + float(hist.get("resto") or progresso.RESTO_PADRAO)
    v_ref = sum(vol.get(w, 0.0) for w in ws_ref) or (statistics.median(vol.values()) if vol else 1.0)
    exp = PREMISSAS["expoente_volume"]
    dbu_h = DBU_H_WAREHOUSE.get(_tam(wh.get("tamanho")), DBU_H_WAREHOUSE[TAMANHO_RECOMENDADO])
    cauda_h = (_f(wh.get("auto_stop")) or 10) / 60 if PREMISSAS["cauda_auto_stop"] else 0.0

    def analise(v: float) -> dict:
        d = d_ref * (max(v, 1.0) / max(v_ref, 1.0)) ** exp
        return {"volume": int(v), "duracao_s": round(d, 1), "custo": round((d / 3600 + cauda_h) * dbu_h * preco_sql_dbu, 2)}

    # workspace_id '0' são eventos da conta (Unity Catalog): contam em "todos", não como um workspace.
    ordenados = sorted(((w, v) for w, v in vol.items() if w != "0"), key=lambda x: -x[1])
    escopos: dict[str, dict] = {}
    if ws_hub and ws_hub in vol:
        escopos["hub"] = {**analise(vol[ws_hub]), "workspaces": 1, "workspace_id": ws_hub, "nome": nomes.get(ws_hub, ws_hub)}
    if ordenados:
        med = ordenados[len(ordenados) // 2]
        escopos["mediano"] = {**analise(med[1]), "workspaces": 1, "workspace_id": med[0], "nome": nomes.get(med[0], med[0])}
        escopos["maior"] = {**analise(ordenados[0][1]), "workspaces": 1, "workspace_id": ordenados[0][0],
                            "nome": nomes.get(ordenados[0][0], ordenados[0][0])}
        escopos["todos"] = {**analise(sum(vol.values())), "workspaces": len(ordenados)}
    um = escopos.get("hub") or escopos.get("mediano") or {"custo": 0.0, "duracao_s": 0.0}
    cenarios = []
    for cid, n in PREMISSAS["analises_mes"].items():
        cenarios.append({"id": cid, "analises_mes": n, "um_workspace": round(um["custo"] * n, 2),
                         "todos": round(escopos.get("todos", um)["custo"] * n, 2)})
    return {"origem": origem, "referencia": {"duracao_s": round(d_ref, 1), "volume": int(v_ref), "workspaces": len(ws_ref),
                                             "base": "historico" if hist.get("n") else "padrao", "analises": hist.get("n", 0)},
            "warehouse": {**wh, "dbu_h": dbu_h, "preco_dbu": round(preco_sql_dbu, 4), "custo_hora": round(dbu_h * preco_sql_dbu, 2),
                          "cauda_h": round(cauda_h, 3)},
            "escopos": escopos, "cenarios": cenarios,
            "por_workspace": [{"workspace_id": w, "nome": nomes.get(w, w), **analise(v)} for w, v in ordenados[:15]],
            "total_workspaces": len(ordenados)}


def por_check(rows: list[dict] | None) -> list[dict]:
    """Tempo de tarefa e bytes por check nas consultas do SP do app (cada consulta de regra é uma execução do check)."""
    rows = [r for r in rows or [] if r.get("check_id")]
    total = sum(_f(r.get("task_s")) for r in rows) or 1.0
    return [{"check_id": r["check_id"], "consultas": int(_f(r.get("consultas"))), "task_s": round(_f(r.get("task_s")), 1),
             "pct_task": round(_f(r.get("task_s")) / total, 4), "bytes": int(_f(r.get("bytes"))),
             "task_s_por_execucao": round(_f(r.get("task_s")) / max(_f(r.get("consultas")), 1), 1),
             "dur_s_por_execucao": round(_f(r.get("dur_s")) / max(_f(r.get("consultas")), 1), 1),
             "bytes_por_execucao": int(_f(r.get("bytes")) / max(_f(r.get("consultas")), 1))}
            for r in sorted(rows, key=lambda r: -_f(r.get("task_s")))]


def recomendacoes(wh: dict, desligados_real: list[str], app_fixo: dict, cenarios: list[dict],
                  checks: list[dict] | None = None) -> list[dict]:
    tam = _tam(wh.get("tamanho"))
    grande = tam in _ORDEM_TAMANHO and _ORDEM_TAMANHO.index(tam) > _ORDEM_TAMANHO.index(TAMANHO_RECOMENDADO)
    auto = _f(wh.get("auto_stop"))
    return [
        {"id": "warehouse_serverless", "ok": str(wh.get("tipo") or "").upper() == "SERVERLESS", "atual": wh.get("tipo") or "—"},
        {"id": "warehouse_pequeno", "ok": not grande, "atual": wh.get("tamanho") or "—", "alvo": TAMANHO_RECOMENDADO},
        {"id": "auto_stop_curto", "ok": 0 < auto <= PREMISSAS["auto_stop_recomendado_min"], "atual": int(auto) if auto else None,
         "alvo": PREMISSAS["auto_stop_recomendado_min"]},
        {"id": "c25_job_diario", "ok": "C25" in desligados_real},
        *([{"id": "check_pesado", "ok": checks[0]["pct_task"] < 0.4, "check": checks[0]["check_id"],
            "pct": round(100 * checks[0]["pct_task"]), "tb": round(checks[0]["bytes"] / 1e12, 2)}] if checks else []),
        {"id": "parar_app", "ok": False, "economia": round(app_fixo["mensal_ligado"] - app_fixo["mensal_expediente"], 2)},
    ]


def calcular(*, cfg: dict, dias: int, medido_rows: list[dict] | None, consultas: dict | None, precos: list[dict],
             volumes: list[dict] | None, tabelas: list[dict], hist: dict, ws_ref: list[str], origem_volumes: str,
             ws_hub: str | None, nomes: dict[str, str], n_analises: int, n_chamadas_ia: int, tier: str,
             avisos: list[str] | None = None, por_check_rows: list[dict] | None = None) -> dict:
    medido_rows = medido_rows or []
    pr = Precos(cfg, medido_rows)
    whr = next((r for r in precos if r.get("tipo") == "warehouse"), {})
    wh = {"id": whr.get("chave") or cfg.get("warehouse_id"), "nome": whr.get("nome"), "tipo": whr.get("sku_ou_tipo"),
          "tamanho": whr.get("tamanho"), "auto_stop": _f(whr.get("valor")) or None}
    sku_wh = next((r["sku_name"] for r in medido_rows if r["componente"] == "warehouse"), None)
    sku_app = next((r["sku_name"] for r in medido_rows if r["componente"] == "app"), None)
    pl, pc, sku_wh = _preco_sku(precos, sku_wh, "SERVERLESS_SQL_COMPUTE", tier)
    preco_sql = pr.dbu(pl, _f(pc) or None)
    al, ac, sku_app = _preco_sku(precos, sku_app, "ALL_PURPOSE_SERVERLESS_COMPUTE", tier)
    preco_app = pr.dbu(al, _f(ac) or None)
    ia_row = next((r for r in medido_rows if r["componente"] == "ia"), None)
    preco_ia = pr.moeda(_f(ia_row["usd_lista"]) / _f(ia_row["quantidade"])) if ia_row and _f(ia_row.get("quantidade")) else \
        pr.moeda(0.07)
    checks = por_check(por_check_rows)
    # Nº de análises no período: execuções do C01 pelo SP do app (roda uma vez por origem em toda análise);
    # sem histórico de consultas, a auditoria do app.
    n_analises = next((c["consultas"] for c in checks if c["check_id"] == "C01"), 0) or n_analises
    med = medir(cfg, pr, medido_rows, consultas, tabelas, dias, n_analises, n_chamadas_ia, preco_ia) if medido_rows or consultas else None
    if med is not None:
        med["por_check"] = checks[:12]
    dbu_h_app = (med or {}).get("app", {}).get("dbu_h") or DBU_H_APP.get(_tam((med or {}).get("app", {}).get("tamanho")), 0.5)
    app_fixo = {"dbu_h": dbu_h_app, "preco_dbu": round(preco_app, 4), "sku": sku_app,
                "mensal_ligado": round(dbu_h_app * PREMISSAS["horas_mes_ligado"] * preco_app, 2),
                "mensal_expediente": round(dbu_h_app * PREMISSAS["horas_mes_expediente"] * preco_app, 2)}
    desligados = (cfg.get("checks_desligados") or {})
    proj = projetar(cfg, pr, volumes or [], hist, ws_ref, origem_volumes, ws_hub, nomes, wh, preco_sql,
                    [r.id for r in rules.ALL_RULES], desligados.get(origem_volumes) or []) if volumes else None
    variaveis_mes = round(((med or {}).get("ia", {}).get("valor", 0.0) + (med or {}).get("jobs", {}).get("valor", 0.0))
                          * 30 / max((med or {}).get("dias_observados") or dias, 1), 2)
    if proj:
        for c in proj["cenarios"]:
            c["total_um"] = round(c["um_workspace"] + app_fixo["mensal_ligado"] + variaveis_mes, 2)
            c["total_todos"] = round(c["todos"] + app_fixo["mensal_ligado"] + variaveis_mes, 2)
    return {"moeda": cfg["moeda"], "cambio": pr.cambio, "desconto": pr.desconto, "fonte_desconto": pr.fonte,
            "medido": med, "projecao": proj, "app_fixo": app_fixo, "variaveis_mes": variaveis_mes,
            "recomendacoes": recomendacoes(wh, desligados.get("real") or [], app_fixo, (proj or {}).get("cenarios") or [], checks),
            "premissas": {**PREMISSAS, "dbu_h_warehouse": DBU_H_WAREHOUSE, "dbu_h_app": DBU_H_APP, "preco_sql_dbu": round(preco_sql, 4),
                          "sku_sql": sku_wh, "preco_ia_dbu": round(preco_ia, 4)},
            "avisos": avisos or []}


# --------------------------------------------------------------------------- coleta (só leitura)

# Fonte sem view no sintético (o preset não gera histórico de consultas): vira uma tabela vazia.
_VAZIAS = {"query_history": "(SELECT CAST(NULL AS STRING) AS workspace_id, CAST(NULL AS TIMESTAMP) AS start_time WHERE false)"}


class _SemFonte:
    def __init__(self, cfg: dict, origem: str):
        self._s = sources.Sources(cfg, origem)

    def __getattr__(self, name: str) -> str:
        return _VAZIAS[name] if name in _VAZIAS else getattr(self._s, name)


def _sql(runner, nome: str, cfg: dict, origem: str, params: dict, avisos: list[str]) -> list[dict]:
    """Roda pela camada de fontes. Se a view não existir: na origem real, lê a system table direto (ex.:
    query_history no demo); na sintética, a fonte vira vazia. Nos dois casos, registra o aviso."""
    try:
        return runner.sql(rules.render(nome, cfg, origem), params, timeout_s=600)
    except Exception as e:  # noqa: BLE001
        msg = getattr(e, "message", str(e))
        if "TABLE_OR_VIEW_NOT_FOUND" not in msg:
            raise
        if origem == "real":
            avisos.append(f"system_direto:{nome}")
            return runner.sql(catalogo.sql_sistema(nome), params, timeout_s=600)
        avisos.append(f"fonte_vazia:{nome}")
        s = _SemFonte(cfg, origem)
        sql = rules.engine.render_fontes(nome, s)
        return runner.sql(sql, params, timeout_s=600)


def tabelas_controle(runner, cfg: dict) -> list[dict]:
    out = []
    for nome, fq in catalogo._tabelas_controle(cfg).items():
        try:
            d = (runner.sql(f"DESCRIBE DETAIL {'.'.join(f'`{p}`' for p in fq.split('.'))}") or [{}])[0]
            out.append({"tabela": fq, "bytes": int(_f(d.get("sizeInBytes"))), "arquivos": int(_f(d.get("numFiles")))})
        except Exception:  # noqa: BLE001 - tabela ainda não criada ou sem acesso
            out.append({"tabela": fq, "bytes": 0, "arquivos": 0, "ausente": True})
    return out


def coletar(runner, cfg: dict, *, fonte: str, dias: int, identidade: dict, ws_hub: str | None, scans: list[dict],
            n_analises: int, n_chamadas_ia: int, tier: str, cloud: str, nomes: dict[str, str],
            ao_progresso: Callable[[str], None] | None = None) -> dict:
    avisos: list[str] = []
    passo = ao_progresso or (lambda s: None)
    tem_real = "real" in sources.origens(cfg, "misto") or cfg["modo"] == "producao"
    params = {"dias": dias, "app": identidade.get("app") or "", "sp": identidade.get("sp") or "",
              "endpoint": cfg.get("llm_endpoint") or "", "warehouse": cfg.get("warehouse_id") or "",
              "jobs": ",".join(identidade.get("jobs") or []), "workspace": ws_hub or "", "cloud": cloud}
    medido = consultas = checks = None
    precos: list[dict] = []
    tabelas: list[dict] = []
    if tem_real:
        passo("medido")
        medido = _sql(runner, "custo_app_medido.sql", cfg, "real", params, avisos)
        passo("consultas")
        try:
            consultas = (_sql(runner, "custo_app_consultas.sql", cfg, "real", params, avisos) or [None])[0]
            checks = _sql(runner, "custo_app_por_check.sql", cfg, "real", params, avisos)
        except Exception as e:  # noqa: BLE001 - sem query history: a parte do warehouse fica sem medição
            avisos.append("sem_consultas:" + getattr(e, "message", str(e))[:160])
        passo("precos")
        precos = _sql(runner, "custo_app_precos.sql", cfg, "real", params, avisos)
        tabelas = tabelas_controle(runner, cfg)
    else:
        avisos.append("sem_real")
    # Projeção: volumes da fonte pedida (sintético marcado como tal); o misto usa os reais.
    origem_vol = "sintetico" if fonte == "sintetico" else "real"
    if origem_vol == "sintetico":
        avisos.append("volumes_sinteticos")
    passo("volumes")
    try:
        volumes = _sql(runner, "custo_app_volumes.sql", cfg, origem_vol, params, avisos)
    except Exception as e:  # noqa: BLE001
        volumes = None
        avisos.append("sem_volumes:" + getattr(e, "message", str(e))[:160])
    fonte_hist = fonte if fonte != "misto" else "misto"
    hist = progresso.historico(scans, fonte_hist)
    ultima = next((s for s in reversed(scans) if (s.get("fonte") or "sintetico") == fonte_hist), None)
    ws_ref = [str(w) for w in (ultima or {}).get("workspaces") or ([ws_hub] if ws_hub else [])]
    return calcular(cfg=cfg, dias=dias, medido_rows=medido, consultas=consultas, precos=precos, volumes=volumes,
                    tabelas=tabelas, hist=hist, ws_ref=ws_ref, origem_volumes=origem_vol, ws_hub=ws_hub, nomes=nomes,
                    n_analises=n_analises, n_chamadas_ia=n_chamadas_ia, tier=tier, avisos=avisos, por_check_rows=checks)
