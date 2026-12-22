"""Custo de rodar o app: medido (rateio do warehouse, IA, jobs, mês equivalente), preços (contrato ou lista com
desconto), projeção por volume, cenários e recomendações, com dados mockados; coleta só leitura com fallback."""

import time

import pytest

import custo_app
import progresso
import rules

SP = "sp-app-id"


def _medido(contrato=False):
    def linha(comp, sku, q, usd, horas=0, d0="2026-11-24", d1="2026-11-26", tam=None):
        return {"componente": comp, "sku_name": sku, "usage_unit": "DBU", "quantidade": q, "usd_lista": usd,
                "usd_contrato": usd * 0.8 if contrato else None, "linhas_contrato": 3 if contrato else 0,
                "horas_com_uso": horas, "primeiro_dia": d0, "ultimo_dia": d1, "tamanho_app": tam}
    return [linha("app", "ENTERPRISE_ALL_PURPOSE_SERVERLESS_COMPUTE_X", 24.0, 24.0, horas=48, tam="MEDIUM"),
            linha("warehouse", "ENTERPRISE_SERVERLESS_SQL_COMPUTE_X", 1000.0, 700.0, horas=700, d0="2026-10-28"),
            linha("ia", "ENTERPRISE_ANTHROPIC_MODEL_SERVING", 2.0, 0.14, horas=4),
            linha("jobs", "ENTERPRISE_JOBS_SERVERLESS_COMPUTE_X", 0.1, 0.05, horas=2)]


CONSULTAS = {"consultas_total": 1000, "task_s_total": 10000, "dur_s_total": 5000, "consultas_app": 100, "task_s_app": 2500,
             "dur_s_app": 600, "bytes_app": 5e12, "dias_app": 3, "consultas_outros": 7, "task_s_outros": 30}
PRECOS = [{"tipo": "warehouse", "chave": "wh1", "nome": "Starter", "sku_ou_tipo": "SERVERLESS", "tamanho": "SMALL", "valor": 10.0, "valor2": 1.0},
          {"tipo": "preco", "chave": "ENTERPRISE_SERVERLESS_SQL_COMPUTE_X", "valor": 0.7, "valor2": None},
          {"tipo": "preco", "chave": "ENTERPRISE_ALL_PURPOSE_SERVERLESS_COMPUTE_X", "valor": 1.0, "valor2": None},
          {"tipo": "preco", "chave": "PREMIUM_SERVERLESS_SQL_COMPUTE_X", "valor": 0.5, "valor2": None}]
VOLUMES = [{"workspace_id": "0", "billing": 0, "audit": 10, "consultas": 0, "linhagem": 0, "jobs": 0, "clusters": 0},
           {"workspace_id": "hub", "billing": 100, "audit": 300, "consultas": 0, "linhagem": 0, "jobs": 0, "clusters": 0},
           {"workspace_id": "w2", "billing": 1000, "audit": 600, "consultas": 0, "linhagem": 0, "jobs": 0, "clusters": 0},
           {"workspace_id": "w3", "billing": 10, "audit": 0, "consultas": 0, "linhagem": 0, "jobs": 0, "clusters": 0}]


def _calc(cfg, **kw):
    base = dict(cfg=cfg, dias=30, medido_rows=_medido(), consultas=CONSULTAS, precos=PRECOS, volumes=VOLUMES,
                tabelas=[{"tabela": "c.s.scans", "bytes": 1000, "arquivos": 2}], hist={"n": 0}, ws_ref=["hub"],
                origem_volumes="real", ws_hub="hub", nomes={"hub": "hub-plataforma"}, n_analises=10, n_chamadas_ia=0,
                tier="ENTERPRISE", por_check_rows=[{"check_id": "C07", "consultas": 10, "task_s": 800, "dur_s": 100, "bytes": 4e12},
                                                   {"check_id": "C01", "consultas": 10, "task_s": 200, "dur_s": 50, "bytes": 1e11},
                                                   {"check_id": "", "consultas": 50, "task_s": 5, "dur_s": 5, "bytes": 0}])
    base.update(kw)
    return custo_app.calcular(**base)


def test_precos_lista_com_desconto_ou_contrato(cfg):
    cfg = {**cfg, "desconto": 0.25, "cambio": 5.0}
    pr = custo_app.Precos(cfg, _medido())
    assert pr.fonte == "parametro" and pr.desconto == 0.25 and pr.moeda(10) == 37.5
    pc = custo_app.Precos(cfg, _medido(contrato=True))
    assert pc.fonte == "account_prices" and pc.desconto == pytest.approx(0.2)
    assert pc.moeda(10, 8) == 40.0, "com contrato, vale o valor do contrato"


def test_medido_rateio_do_warehouse_ia_jobs_e_mes_equivalente(cfg):
    cfg = {**cfg, "desconto": 0.0, "cambio": 2.0}
    m = _calc(cfg)["medido"]
    assert m["app"]["valor"] == 48.0 and m["app"]["dbu_h"] == 0.5 and m["app"]["tamanho"] == "MEDIUM"
    assert m["warehouse"]["parcela"] == 0.25 and m["warehouse"]["valor_total"] == 1400.0 and m["warehouse"]["valor_app"] == 350.0
    assert m["ia"] == {"dbu": 2.0, "valor": 0.28, "fonte": "billing"}
    assert m["jobs"]["valor"] == 0.1
    assert m["dias_observados"] == 3 and m["desde"] == "2026-11-24", "o app existe há 3 dias no período"
    assert m["total_periodo"] == pytest.approx(48 + 350 + 0.28 + 0.1)
    assert m["mensal_equivalente"] == pytest.approx(m["total_periodo"] * 10, rel=1e-3)
    assert m["analises_periodo"] == 10 and m["por_analise"] == 35.0 and m["bytes_por_analise"] == 5e11, "análises = execuções do C01"
    assert m["tabelas"]["bytes"] == 1000
    assert [c["check_id"] for c in m["por_check"]] == ["C07", "C01"], "consultas sem comentário de check ficam de fora"
    assert m["por_check"][0]["pct_task"] == 0.8 and m["por_check"][0]["task_s_por_execucao"] == 80


def test_ia_estimada_sem_billing(cfg):
    rows = [r for r in _medido() if r["componente"] != "ia"]
    m = _calc({**cfg, "desconto": 0.0, "cambio": 1.0}, medido_rows=rows, n_chamadas_ia=10)["medido"]
    p = custo_app.PREMISSAS
    dbu = 10 * (p["tokens_entrada"] * p["dbu_por_milhao_entrada"] + p["tokens_saida"] * p["dbu_por_milhao_saida"]) / 1e6
    assert m["ia"]["fonte"] == "estimativa" and m["ia"]["dbu"] == pytest.approx(dbu, abs=1e-3)
    assert m["ia"]["valor"] == pytest.approx(dbu * 0.07, abs=0.01)


def test_projecao_por_volume_e_custo_do_warehouse(cfg):
    cfg = {**cfg, "desconto": 0.0, "cambio": 1.0, "checks_desligados": {}}
    r = _calc(cfg)
    p = r["projecao"]
    n = len(rules.ALL_RULES)
    d_ref = progresso.makespan([progresso.SEG_PADRAO] * n) + progresso.RESTO_PADRAO
    assert p["referencia"]["duracao_s"] == pytest.approx(d_ref, abs=0.1) and p["referencia"]["base"] == "padrao"
    assert p["warehouse"]["dbu_h"] == 12 and p["warehouse"]["preco_dbu"] == 0.7, "SMALL e o SKU medido"
    hub, todos = p["escopos"]["hub"], p["escopos"]["todos"]
    assert hub["duracao_s"] == pytest.approx(d_ref, abs=0.1) and hub["nome"] == "hub-plataforma"
    assert todos["workspaces"] == 3 and todos["volume"] == 2020, "eventos da conta (workspace 0) entram em todos"
    assert todos["duracao_s"] == pytest.approx(d_ref * (2020 / 400) ** 0.5, rel=1e-3)
    assert hub["custo"] == pytest.approx((d_ref / 3600 + 10 / 60) * 12 * 0.7, abs=0.01), "inclui a cauda do auto-stop"
    assert p["escopos"]["maior"]["workspace_id"] == "w2"
    assert [w["workspace_id"] for w in p["por_workspace"]] == ["w2", "hub", "w3"]


def test_projecao_usa_historico_da_origem(cfg):
    hist = {"n": 2, "checks": {(c, "real"): 30.0 for c in [r.id for r in rules.ALL_RULES]}, "resto": 10.0}
    p = _calc({**cfg, "checks_desligados": {}}, hist=hist)["projecao"]
    assert p["referencia"]["base"] == "historico"
    assert p["referencia"]["duracao_s"] == pytest.approx(progresso.makespan([30.0] * len(rules.ALL_RULES)) + 10)
    desl = _calc({**cfg, "checks_desligados": {"real": [r.id for r in rules.ALL_RULES]}}, hist=hist)["projecao"]
    assert desl["referencia"]["duracao_s"] == 10.0, "checks desligados na origem não contam"


def test_cenarios_somam_app_fixo_e_variaveis(cfg):
    cfg = {**cfg, "desconto": 0.0, "cambio": 1.0}
    r = _calc(cfg)
    fixo = r["app_fixo"]
    assert fixo["dbu_h"] == 0.5 and fixo["preco_dbu"] == 1.0
    assert fixo["mensal_ligado"] == 365.0 and fixo["mensal_expediente"] == 110.0
    assert r["variaveis_mes"] == pytest.approx((0.14 + 0.05) * 10, abs=0.01)
    um = r["projecao"]["escopos"]["hub"]["custo"]
    por = {c["id"]: c for c in r["projecao"]["cenarios"]}
    assert set(por) == {"diaria", "semanal", "sob_demanda"}
    assert por["diaria"]["um_workspace"] == pytest.approx(um * 30, abs=0.01)
    assert por["semanal"]["total_todos"] == pytest.approx(por["semanal"]["todos"] + 365.0 + r["variaveis_mes"], abs=0.01)


def test_recomendacoes(cfg):
    r = {x["id"]: x for x in _calc({**cfg, "checks_desligados": {"real": ["C25"]}})["recomendacoes"]}
    assert r["warehouse_serverless"]["ok"] and r["warehouse_pequeno"]["ok"]
    assert not r["auto_stop_curto"]["ok"] and r["auto_stop_curto"]["atual"] == 10
    assert r["c25_job_diario"]["ok"]
    assert not r["check_pesado"]["ok"] and r["check_pesado"]["check"] == "C07" and r["check_pesado"]["pct"] == 80
    assert r["parar_app"]["economia"] > 0
    grande = [{**PRECOS[0], "sku_ou_tipo": "PRO", "tamanho": "LARGE", "valor": 5.0}] + PRECOS[1:]
    r2 = {x["id"]: x for x in _calc({**cfg, "checks_desligados": {}}, precos=grande)["recomendacoes"]}
    assert not r2["warehouse_serverless"]["ok"] and not r2["warehouse_pequeno"]["ok"] and r2["auto_stop_curto"]["ok"]
    assert not r2["c25_job_diario"]["ok"]


def test_sem_real_e_sem_volumes(cfg):
    r = _calc(cfg, medido_rows=[], consultas=None, volumes=None)
    assert r["medido"] is None and r["projecao"] is None and r["app_fixo"]["dbu_h"] == 0.5


class _Runner:
    """Simula o warehouse: a view de query_history não existe na camada de fontes real."""

    def __init__(self):
        self.sqls = []

    def sql(self, statement, params=None, **kw):
        self.sqls.append(statement)
        assert not statement.lstrip().upper().startswith(("INSERT", "CREATE", "DELETE", "UPDATE", "MERGE", "DROP")), "só leitura"
        if "`query_history`" in statement:
            raise RuntimeError("[TABLE_OR_VIEW_NOT_FOUND] query_history")
        if "regexp_extract" in statement:
            return [{"check_id": "C07", "consultas": 2, "task_s": 10, "dur_s": 2, "bytes": 100}]
        if "consultas_total" in statement:
            return [CONSULTAS]
        if "custo_app" in statement or "componente" in statement:
            return _medido()
        if "'warehouse' AS tipo" in statement:
            return PRECOS
        if "count(DISTINCT cluster_id)" in statement:
            return VOLUMES
        if statement.startswith("DESCRIBE DETAIL"):
            return [{"sizeInBytes": 2048, "numFiles": 3}]
        return []


def test_coleta_com_fallback_para_system_table(cfg):
    run = _Runner()
    res = custo_app.coletar(run, cfg, fonte="real", dias=30, identidade={"app": "a", "sp": SP, "jobs": ["j"]}, ws_hub="hub",
                            scans=[], n_analises=1, n_chamadas_ia=0, tier="ENTERPRISE", cloud="aws", nomes={})
    assert "system_direto:custo_app_consultas.sql" in res["avisos"] and "system_direto:custo_app_volumes.sql" in res["avisos"]
    assert any("system.query.history" in s for s in run.sqls)
    assert res["medido"]["warehouse"]["parcela"] == 0.25 and res["medido"]["tabelas"]["bytes"] == 2048 * 6
    assert res["projecao"]["origem"] == "real" and res["medido"]["por_check"][0]["check_id"] == "C07"


def test_coleta_sintetica_marca_volumes(cfg):
    run = _Runner()
    res = custo_app.coletar(run, cfg, fonte="sintetico", dias=30, identidade={"app": "a", "sp": SP, "jobs": []}, ws_hub="hub",
                            scans=[], n_analises=0, n_chamadas_ia=0, tier="ENTERPRISE", cloud="aws", nomes={})
    assert "volumes_sinteticos" in res["avisos"] and res["projecao"]["origem"] == "sintetico"
    assert res["medido"] is not None, "o medido vem sempre do real"


def test_sql_do_custo_renderiza_pela_camada_de_fontes(cfg):
    for nome in ("custo_app_medido.sql", "custo_app_consultas.sql", "custo_app_volumes.sql", "custo_app_precos.sql",
                 "custo_app_por_check.sql"):
        sql = rules.render(nome, cfg, "real")
        assert "{{" not in sql and f"`{cfg['catalogo_app']}`" in sql and "system." not in sql.split("--")[0]


def test_endpoint_devolve_job_e_depois_cache(monkeypatch):
    import app as A
    from store import MemoryStore

    monkeypatch.setattr(A, "STORE", MemoryStore())
    monkeypatch.setattr(A, "pessoa", lambda request, papel="usuario": None)
    monkeypatch.setattr(A, "_fonte", lambda v: v)
    monkeypatch.setattr(A, "_tier", lambda o: "ENTERPRISE")
    monkeypatch.setattr(A, "_identidade_app", lambda: {"app": "a", "sp": SP, "jobs": []})
    monkeypatch.setattr(A, "_ws_meta", lambda f: {"hub": {"workspace_name": "hub-plataforma", "hub": True}})
    monkeypatch.setattr(A, "READER", _Runner())
    monkeypatch.setattr(A, "_CUSTO_APP", {})
    r = A.custo_app_get(None, "real", 30, False)
    assert "job_id" in r
    for _ in range(200):
        if A._jobs[r["job_id"]]["state"] != "running":
            break
        time.sleep(0.05)
    assert A._jobs[r["job_id"]]["state"] == "done", A._jobs[r["job_id"]].get("error")
    cache = A.custo_app_get(None, "real", 30, False)
    assert cache["fonte"] == "real" and cache["projecao"]["escopos"]["hub"]["nome"] == "hub-plataforma"
    assert "job_id" in A.custo_app_get(None, "real", 30, True), "recalcular inicia outro cálculo"
