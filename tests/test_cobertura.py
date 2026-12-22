"""Checks da cobertura de 26/11 (C39 a C44 e C18): SQL sobre a camada de fontes, decisões em Python com
linhas de exemplo, cascata sem dupla contagem e as ações automáticas novas (com as travas)."""

import pytest

import actions
from conftest import HUB
from rules import checks4
from rules.cascata import cascata
from rules.engine import money, render
from store import MemoryStore
from test_actions import PESSOA, FakeExecutor, FakeWorkspace
from test_rules import ctx


@pytest.mark.parametrize("name", ["c41_serverless_performance.sql", "c42_anomalia_gasto.sql", "c42_recursos.sql",
                                  "c18_serving_custo.sql", "c18_serving_config.sql", "c18_serving_uso.sql",
                                  "c40_sempre_ligado.sql", "c40_demanda_warehouse.sql", "c40_pools.sql",
                                  "c43_spot.sql", "c44_warehouse_dimensionamento.sql", "c39_proposito.sql"])
def test_sql_cobertura_so_le_a_camada_de_fontes(cfg, name):
    for origem, schema in (("sintetico", cfg["schema_fontes"]), ("real", cfg["schema_fontes_real"])):
        sql = render(name, cfg, origem)
        assert "system." not in sql and "{{" not in sql
        assert f"`{cfg['catalogo_app']}`.`{schema}`." in sql
        assert ":workspaces" in sql
        assert ":dias" in sql or name in SO_CONFIGURACAO, "configuração atual não depende do período"


SO_CONFIGURACAO = {"c18_serving_config.sql"}


# --------------------------------------------------------------------------- C41

def _c41(**kw):
    r = {"workspace_id": "111", "tipo": "job", "objeto_id": "77", "nome": "etl_noturno", "trigger_type": "CRON",
         "deployment_kind": None, "tags": {"area": "vendas"}, "paused": False, "execucoes": 180, "dias": 30, "custo_usd": 1000}
    r.update(kw)
    return r


def test_c41_faixa_ponto_central_e_acao_so_para_job(cfg, th):
    c = ctx(cfg, th)
    sql = render("c41_serverless_performance.sql", cfg)
    assert "PERFORMANCE_OPTIMIZED" in sql and "'CRON', 'PERIODIC', 'FILE_ARRIVAL', 'TABLE'" in sql
    assert checks4.C41().params(c)["custo_minimo_usd"] == 50
    job, pipe = checks4.C41().evaluate(c, {"c41_serverless_performance.sql": [
        _c41(), _c41(tipo="pipeline", objeto_id="p-1", nome="dlt_x", trigger_type="TRIGGERED", tags={})]})
    assert job["economia_mensal"] == pytest.approx(money(250, 30, cfg))
    assert job["custo_base_mensal"] == pytest.approx(money(1000, 30, cfg)) and job["custo_ref"] == "job:77"
    assert job["acao"]["tipo"] == "modo_performance_standard" and job["confianca"] == "baixa" and job["area"] == "vendas"
    ev = {e["k"]: e["v"] for e in job["evidencia"]}
    assert ev["faixa_min_mensal"] == pytest.approx(money(100, 30, cfg)) and ev["faixa_max_mensal"] == pytest.approx(money(400, 30, cfg))
    assert "A/B" in job["resumo"]["pt-BR"] and "A/B" in job["resumo"]["en"]
    assert pipe["acao"] is None and pipe["custo_ref"] == "pipeline:p-1", "pipeline: só passo a passo"


def test_c41_travas_bundle_e_sla(cfg, th):
    c = ctx(cfg, th)
    f = checks4.C41().evaluate(c, {"c41_serverless_performance.sql": [_c41(deployment_kind="BUNDLE", tags={"sla": "true"})]})[0]
    assert {t["k"] for t in f["travas"]} == {"bundle", "sla"}


def test_c41_na_cascata_depois_do_c34_sem_somar_duas_vezes(cfg, th):
    fs = [{"id": "a", "check_id": "C41", "economia_mensal": 250, "custo_ref": "job:1", "custo_base_mensal": 1000},
          {"id": "b", "check_id": "C06", "economia_mensal": 900, "custo_ref": "job:1", "custo_base_mensal": 1000}]
    cas = cascata(fs)
    assert cas["por_achado"]["a"] == 250 and cas["por_achado"]["b"] == pytest.approx(750)
    assert cas["liquido"] == pytest.approx(1000)


class WSJobs(FakeWorkspace):
    def __init__(self):
        super().__init__()
        self.jobs["900"] = {"job_id": 900, "creator_user_name": "ana@x", "settings": {
            "name": "les-demo-serverless", "tags": {"les_demo": "true"}, "performance_target": "PERFORMANCE_OPTIMIZED",
            "schedule": {"quartz_cron_expression": "0 0 3 * * ?", "timezone_id": "UTC", "pause_status": "UNPAUSED"},
            "tasks": [{"task_key": "main", "notebook_task": {"notebook_path": "/x"}, "environment_key": "default"}]}}
        self.jobs["901"] = {"job_id": 901, "creator_user_name": "ana@x", "settings": {
            "name": "classic", "tags": {"les_demo": "true"},
            "schedule": {"quartz_cron_expression": "0 0 3 * * ?", "timezone_id": "UTC", "pause_status": "UNPAUSED"},
            "tasks": [{"task_key": "main", "job_cluster_key": "k"}], "job_clusters": [{"job_cluster_key": "k", "new_cluster": {}}]}}
        self.jobs["902"] = {"job_id": 902, "creator_user_name": "ana@x", "settings": {
            "name": "de-outro-time", "tags": {}, "performance_target": "PERFORMANCE_OPTIMIZED",
            "schedule": {"quartz_cron_expression": "0 0 3 * * ?", "timezone_id": "UTC", "pause_status": "UNPAUSED"},
            "tasks": [{"task_key": "main"}]}}


def _fjob(jid):
    return {"id": f"f-{jid}", "check_id": "C41", "workspace_id": "1", "workspace_nome": "hub", "workspace_url": HUB,
            "objeto_tipo": "job", "objeto_id": jid, "objeto_nome": jid, "titulo": {"pt-BR": "t", "en": "t"},
            "acao": {"tipo": "modo_performance_standard", "params": {}}, "travas": [], "origem": "real",
            "extra": {"les_demo": True}}


def test_acao_modo_standard_um_campo_aprovacao_e_reversao(cfg):
    ws = WSJobs()
    motor = actions.Motor(cfg, MemoryStore(), ws.read, FakeExecutor(ws), HUB)
    ch = motor.dry_run(_fjob("900"), {}, PESSOA)
    assert ch["estado"] == "proposta" and ch["risco"] == "medio" and ch["exige_aprovacao"]
    assert ch["diff"] == [{"campo": "performance_target", "antes": "PERFORMANCE_OPTIMIZED", "depois": "STANDARD"}]
    ch = motor.confirmar(ch["change_id"], PESSOA)
    assert ch["estado"] == "aguardando_aprovacao" and ws.writes == []
    ch = motor.aprovar(ch["change_id"], PESSOA, {"usuario", "aprovador"})
    assert ch["estado"] == "aplicada", ch["resultado"]
    assert ws.writes[-1][1] == "/api/2.2/jobs/update" and ws.writes[-1][3]["new_settings"] == {"performance_target": "STANDARD"}
    assert ws.jobs["900"]["settings"]["tasks"][0]["environment_key"] == "default", "tarefas intocadas"
    ch = motor.reverter(ch["change_id"], PESSOA)
    assert ch["estado"] == "revertida" and ws.jobs["900"]["settings"]["performance_target"] == "PERFORMANCE_OPTIMIZED"


def test_acao_modo_standard_travas(cfg):
    ws = WSJobs()
    motor = actions.Motor(cfg, MemoryStore(), ws.read, FakeExecutor(ws), HUB)
    assert {m["k"] for m in motor.dry_run(_fjob("901"), {}, PESSOA)["bloqueios"]} == {"nao_serverless"}
    ws.jobs["900"]["settings"]["deployment"] = {"kind": "BUNDLE"}
    assert motor.dry_run(_fjob("900"), {}, PESSOA)["bloqueios"][0]["k"] == "bundle"
    ch = motor.dry_run(_fjob("902"), {}, PESSOA)
    assert ch["estado"] == "bloqueada" and ch["bloqueios"][0]["k"] == "demo_tag", "modo demo: só objetos com les_demo=true"


# --------------------------------------------------------------------------- C42

def test_c42_alerta_sem_economia_com_recursos_e_periodo_minimo(cfg, th):
    c = ctx(cfg, th)
    p = checks4.C42().params(c)
    assert p["dias"] == 35 and p["janela"] == 7, "a base precisa de dias antes da janela"
    rows = {"c42_anomalia_gasto.sql": [
        {"workspace_id": "111", "produto": "JOBS", "usage_date": "2026-11-23", "custo_dia_usd": 300, "media_base_usd": 75,
         "dias_base": 28, "razao": 4.0, "desvios": 40.0, "tipo": "pico"},
        {"workspace_id": "111", "produto": "JOBS", "usage_date": "2026-11-24", "custo_dia_usd": 280, "media_base_usd": 75,
         "dias_base": 28, "razao": 3.7, "desvios": 37.0, "tipo": "pico"},
        {"workspace_id": "222", "produto": "AI_FUNCTIONS", "usage_date": "2026-11-25", "custo_dia_usd": 210, "media_base_usd": None,
         "dias_base": 0, "razao": None, "desvios": None, "tipo": "novo"}],
        "c42_recursos.sql": [
        {"workspace_id": "111", "produto": "JOBS", "usage_date": "2026-11-23", "recurso_id": "23", "recurso_nome": "rel", "crescimento_usd": 220},
        {"workspace_id": "111", "produto": "JOBS", "usage_date": "2026-11-24", "recurso_id": "23", "recurso_nome": "rel", "crescimento_usd": 200},
        {"workspace_id": "111", "produto": "JOBS", "usage_date": "2026-11-20", "recurso_id": "99", "recurso_nome": "fora", "crescimento_usd": 900}]}
    pico, novo = checks4.C42().evaluate(c, rows)
    assert pico["economia_mensal"] == 0 and pico["acao"] is None and pico["custo_base_mensal"] is None
    conv = (1 - cfg["desconto"]) * cfg["cambio"]
    assert pico["extra"]["custo_acima_base"] == pytest.approx((225 + 205) * conv)
    assert [r["recurso_id"] for r in pico["extra"]["recursos"]] == ["23"], "só os dias do pico entram no drill-down"
    assert pico["extra"]["recursos"][0]["crescimento"] == pytest.approx(420 * conv)
    assert pico["extra"]["datas"] == ["2026-11-23", "2026-11-24"] and "4.0×" in pico["titulo"]["pt-BR"]
    assert novo["extra"]["tipo"] == "novo" and novo["confianca"] == "baixa" and "novo" in novo["titulo"]["pt-BR"]
    assert cascata([pico, novo])["liquido"] == 0, "alerta não entra na cascata"


# --------------------------------------------------------------------------- C18 + C40

def _sv(**kw):
    r = {"workspace_id": "111", "endpoint_id": "ep1", "endpoint_name": "assistente", "serving_type": "FOUNDATION_MODEL",
         "offering_type": "PROVISIONED_THROUGHPUT", "dias_com_custo": 30, "custo_usd": 3000}
    r.update(kw)
    return r


CFG_EP = {"workspace_id": "111", "endpoint_id": "ep1", "endpoint_name": "assistente", "endpoint_delete_time": None,
          "min_concurrency": 0, "min_pt": 50, "compute_type": None, "tipos": "FOUNDATION_MODEL", "entidades": 1}


def test_fontes_de_serving_no_contrato_e_nas_views():
    import sources
    assert sources.SYSTEM["served_entities"] == "system.serving.served_entities"
    assert sources.SYSTEM["endpoint_usage"] == "system.serving.endpoint_usage"
    for nome in ("served_entities", "endpoint_usage", "query_history"):
        assert nome in sources.CONTRATO and nome in sources.DEMO_GERADAS


def test_c18_com_log_provado_e_uso_periodico_fica_baixa(cfg, th):
    c = ctx(cfg, th)
    rows = {"c18_serving_custo.sql": [_sv()], "c18_serving_config.sql": [CFG_EP],
            "c18_serving_uso.sql": [{"workspace_id": "111", "endpoint_id": "ep1", "requisicoes": 0, "requisicoes_90d": 500,
                                     "horas_com_demanda": 0, "ultima_requisicao": "2026-09-20T10:00:00"}]}
    f = checks4.C18().evaluate(c, rows)[0]
    assert f["economia_mensal"] == pytest.approx(money(3000, 30, cfg)) and f["confianca"] == "baixa"
    assert f["extra"]["log_confirmado"] and f["custo_ref"] == "serving:ep1" and "50" in f["resumo"]["pt-BR"]


def test_c18_sem_log_ou_sem_fonte_so_alerta(cfg, th):
    c = ctx(cfg, th)
    sem_log = checks4.C18().evaluate(c, {"c18_serving_custo.sql": [_sv()], "c18_serving_config.sql": [CFG_EP], "c18_serving_uso.sql": []})[0]
    assert sem_log["economia_mensal"] == 0 and sem_log["confianca"] == "baixa" and "usage tracking" in sem_log["resumo"]["pt-BR"]
    faltando = [{"sql": "c18_serving_config.sql", "erro": "TABLE_OR_VIEW_NOT_FOUND"}, {"sql": "c18_serving_uso.sql", "erro": "x"}]
    sem_fonte = checks4.C18().evaluate(c, {"c18_serving_custo.sql": [_sv()], "c18_serving_config.sql": [], "c18_serving_uso.sql": [],
                                           "_faltando": faltando})[0]
    assert sem_fonte["economia_mensal"] == 0 and "system.serving" in sem_fonte["resumo"]["pt-BR"]
    assert not sem_fonte["extra"]["fontes_serving"]
    com_demanda = checks4.C18().evaluate(c, {"c18_serving_custo.sql": [_sv()], "c18_serving_config.sql": [CFG_EP],
                                             "c18_serving_uso.sql": [{"workspace_id": "111", "endpoint_id": "ep1", "requisicoes": 10,
                                                                      "requisicoes_90d": 10}]})
    assert com_demanda == []


def test_c18_e_c40_rodam_sem_system_serving(cfg, th):
    """Fallback: as consultas de serving são opcionais; o check roda só com o billing."""
    from rules import run_rules

    class Runner:
        def sql(self, statement, params=None, **kw):
            if "`served_entities`" in statement or "`endpoint_usage`" in statement:
                raise RuntimeError("[TABLE_OR_VIEW_NOT_FOUND] served_entities")
            if "C18: custo de Model Serving" in statement:
                return [_sv()]
            return []

    res = run_rules(Runner(), ctx(cfg, th), [checks4.C18(), checks4.C40()])
    assert res["status"]["C18"]["status"] == "ok" and set(res["status"]["C18"]["parcial"]) == {"c18_serving_config.sql", "c18_serving_uso.sql"}
    assert res["status"]["C40"]["status"] == "ok"
    assert [f["check_id"] for f in res["findings"]] == ["C18"] and res["findings"][0]["confianca"] == "baixa"


def _c40(**kw):
    r = {"workspace_id": "111", "produto": "SQL", "tipo": "warehouse", "recurso_id": "wh1", "recurso_nome": "wh-diretoria", "projeto": None,
         "lakebase_sempre_ligado": False, "warehouse_type": "SERVERLESS", "warehouse_size": "LARGE", "min_clusters": 3, "max_clusters": 6,
         "auto_stop_minutes": 10, "tags": {"area": "financeiro"}, "horas_com_custo": 720, "horas_periodo": 720, "frac_horas": 1.0,
         "custo_usd": 6000}
    r.update(kw)
    return r


def test_c40_warehouse_min_clusters_com_demanda_medida_e_acao(cfg, th):
    c = ctx(cfg, th)
    rows = {"c40_sempre_ligado.sql": [_c40(), _c40(recurso_id="wh2", min_clusters=1), _c40(recurso_id="wh3", warehouse_type=None)],
            "c40_demanda_warehouse.sql": [{"workspace_id": "111", "warehouse_id": "wh1", "consultas": 5000, "horas_com_demanda": 240}],
            "c40_pools.sql": [], "c18_serving_config.sql": [], "c18_serving_uso.sql": []}
    fs = checks4.C40().evaluate(c, rows)
    assert [f["objeto_id"] for f in fs] == ["wh1"], "serverless com min 1 e warehouse sem configuração ficam fora"
    f = fs[0]
    # 2/3 dos clusters × 2/3 das horas ociosas
    assert f["economia_mensal"] == pytest.approx(money(6000 * 2 / 3 * (1 - 240 / 720), 30, cfg), rel=1e-3)
    assert f["acao"] == {"tipo": "min_clusters_warehouse", "params": {"atual": 3, "novo": 1}} and f["confianca"] == "media"
    assert f["custo_ref"] == "warehouse:wh1" and f["area"] == "financeiro"


def test_c40_premissa_pelo_proposito_e_pool_sem_dupla_contagem(cfg, th):
    c = ctx(cfg, th)
    c.propositos = {"111": {"proposito": "desenvolvimento"}, "222": {"proposito": "producao"}}
    rows = {"c40_sempre_ligado.sql": [
        _c40(tipo="lakebase", produto="LAKEBASE", recurso_id="ep-lb", recurso_nome=None, projeto="p1", lakebase_sempre_ligado=True,
             warehouse_type=None, min_clusters=None, custo_usd=1000),
        _c40(workspace_id="222", tipo="lakebase", produto="LAKEBASE", recurso_id="ep-lb2", recurso_nome=None, lakebase_sempre_ligado=True,
             warehouse_type=None, min_clusters=None, custo_usd=1000)],
        "c40_pools.sql": [{"workspace_id": "111", "instance_pool_id": "pool1", "instance_pool_name": "p", "node_type": "n2-standard-8",
                           "min_idle_instances": 4, "idle_instance_autotermination_minutes": 60}],
        "c18_serving_config.sql": [], "c18_serving_uso.sql": [], "c40_demanda_warehouse.sql": []}
    dev, prod, pool = checks4.C40().evaluate(c, rows)
    assert dev["economia_mensal"] == pytest.approx(money(500, 30, cfg)) and dev["confianca"] == "baixa"
    assert prod["economia_mensal"] == 0, "produção: sem premissa, só informativo"
    assert pool["economia_mensal"] == 0 and pool["custo_ref"] == "pool:pool1" and "C21" in pool["resumo"]["pt-BR"]


def test_c40_serving_escala_a_zero_configurada_fica_fora(cfg, th):
    c = ctx(cfg, th)
    serv = _c40(tipo="serving", produto="MODEL_SERVING", recurso_id="ep1", warehouse_type=None, min_clusters=None)
    base = {"c40_sempre_ligado.sql": [serv], "c40_pools.sql": [], "c40_demanda_warehouse.sql": [], "c18_serving_uso.sql": []}
    assert checks4.C40().evaluate(c, {**base, "c18_serving_config.sql": [{**CFG_EP, "min_pt": 0}]}) == []
    f = checks4.C40().evaluate(c, {**base, "c18_serving_config.sql": [CFG_EP], "c18_serving_uso.sql": [
        {"workspace_id": "111", "endpoint_id": "ep1", "requisicoes": 900, "requisicoes_90d": 2000, "horas_com_demanda": 180}]})[0]
    assert f["economia_mensal"] == pytest.approx(money(6000 * 0.75, 30, cfg)) and f["extra"]["fonte_demanda"] == "medida"


def test_cascata_c18_e_c40_no_mesmo_endpoint_contam_uma_vez_e_c40_antes_do_c44():
    fs = [{"id": "a", "check_id": "C18", "economia_mensal": 1000, "custo_ref": "serving:1", "custo_base_mensal": 1000},
          {"id": "b", "check_id": "C40", "economia_mensal": 1000, "custo_ref": "serving:1", "custo_base_mensal": 1000},
          {"id": "c", "check_id": "C40", "economia_mensal": 400, "custo_ref": "warehouse:9", "custo_base_mensal": 1000},
          {"id": "d", "check_id": "C44", "economia_mensal": 300, "custo_ref": "warehouse:9", "custo_base_mensal": 1000},
          {"id": "e", "check_id": "C05", "economia_mensal": 100, "custo_ref": "warehouse:9", "custo_base_mensal": 1000}]
    cas = cascata(fs)
    assert cas["por_achado"]["a"] + cas["por_achado"].get("b", 0) == 1000
    # warehouse: C40 tira 400; C44 atua sobre 600 (30%) = 180; C05 sobre 420 (10%) = 42
    assert cas["por_achado"]["c"] == 400 and cas["por_achado"]["d"] == pytest.approx(180) and cas["por_achado"]["e"] == pytest.approx(42)


class WSWh(FakeWorkspace):
    def __init__(self):
        super().__init__()
        self.warehouses["wh-min"] = {"id": "wh-min", "name": "les-demo-wh-min", "cluster_size": "Small", "auto_stop_mins": 10, "state": "RUNNING",
                                     "warehouse_type": "PRO", "enable_serverless_compute": True, "min_num_clusters": 3, "max_num_clusters": 6,
                                     "tags": {"custom_tags": [{"key": "les_demo", "value": "true"}]}}


def _fwh(wid):
    return {"id": f"f-{wid}", "check_id": "C40", "workspace_id": "1", "workspace_nome": "hub", "workspace_url": HUB,
            "objeto_tipo": "warehouse", "objeto_id": wid, "objeto_nome": wid, "titulo": {"pt-BR": "t", "en": "t"},
            "acao": {"tipo": "min_clusters_warehouse", "params": {"atual": 3, "novo": 1}}, "travas": [], "origem": "real",
            "extra": {"les_demo": True}}


def test_acao_min_clusters_baixo_risco_aplica_e_reverte(cfg):
    ws = WSWh()
    motor = actions.Motor(cfg, MemoryStore(), ws.read, FakeExecutor(ws), HUB)
    ch = motor.dry_run(_fwh("wh-min"), {}, PESSOA)
    assert ch["risco"] == "baixo" and ch["diff"] == [{"campo": "min_num_clusters", "antes": 3, "depois": 1}]
    ch = motor.confirmar(ch["change_id"], PESSOA)
    assert ch["estado"] == "aplicada", ch["resultado"]
    body = ws.writes[-1][3]
    assert body["min_num_clusters"] == 1 and body["max_num_clusters"] == 6 and body["auto_stop_mins"] == 10, "só o mínimo muda"
    ch = motor.reverter(ch["change_id"], PESSOA)
    assert ch["estado"] == "revertida" and ws.warehouses["wh-min"]["min_num_clusters"] == 3
    ch = motor.dry_run(_fwh("wh-demo"), {}, PESSOA)
    assert ch["estado"] == "bloqueada" and ch["bloqueios"][0]["k"] == "ja_minimo"
    ch = motor.dry_run(_fwh("wh-outro"), {}, PESSOA)
    assert "demo_tag" in {m["k"] for m in ch["bloqueios"]}


# --------------------------------------------------------------------------- C43

def _c43(**kw):
    r = {"workspace_id": "111", "objeto_tipo": "cluster", "objeto_id": "k1", "exemplo_cluster": "ap-ds", "worker_node_type": "n2-highmem-16",
         "availability": "ON_DEMAND_GCP", "first_on_demand": None, "workers_max": 8, "workers_min": 2, "owned_by": "x", "tags": {"area": "dados"},
         "clusters": 1, "cluster_ids": ["k1"], "cluster_dias": 30, "custo_dbu_usd": 3000, "horas": 720, "horas_workers": 0,
         "continuo": False, "trigger_type": None, "deployment_kind": None, "job_nome": None}
    r.update(kw)
    return r


def test_c43_vm_dos_workers_desconto_e_gcp_a_validar(cfg, th):
    import guides
    c = ctx(cfg, th)
    preco = c.adapter.preco_vm("n2-highmem-16", cfg.get("regiao", ""))
    fs = checks4.C43().evaluate(c, {"c43_spot.sql": [_c43(), _c43(objeto_id="k2", continuo=True),
                                                     _c43(objeto_id="k3", tags={"sla": "true"})]})
    assert [f["objeto_id"] for f in fs] == ["k1"], "streaming contínuo e SLA ficam fora"
    f = fs[0]
    vm = preco * 720 * 5
    assert f["economia_mensal"] == pytest.approx(money(vm * 0.6 * 0.9, 30, cfg), rel=1e-3)
    assert f["extra"]["spot"]["availability"] == "PREEMPTIBLE_WITH_FALLBACK_GCP" and not f["extra"]["spot"]["validado"]
    assert f["confianca"] == "baixa" and "piloto" in f["resumo"]["pt-BR"] and f["custo_ref"] == "vm:cluster:k1"
    for lang in ("pt-BR", "en"):
        md = guides.render(f, lang, cfg)["markdown"]
        assert "gcp_attributes" in md and "PREEMPTIBLE_WITH_FALLBACK_GCP" in md


def test_c43_aws_medido_por_cloud_infra_cost(cfg, th):
    import adapters
    c = ctx(cfg, th)
    c.adapter = adapters.para("aws")
    c.vm_cluster = {"j-1": 400.0, "j-2": 600.0}
    f = checks4.C43().evaluate(c, {"c43_spot.sql": [_c43(objeto_tipo="job", objeto_id="77", job_nome="etl", availability="ON_DEMAND",
                                                         worker_node_type="m5d.xlarge", clusters=4, cluster_ids=["j-1", "j-2"])]})[0]
    assert f["objeto_nome"] == "etl" and f["extra"]["fonte_vm"] == "cloud_infra_cost" and f["confianca"] == "media"
    # VM medida de 2 de 4 clusters, escalada para os 4, × 85% de workers
    assert f["extra"]["custo_vm_workers_usd"] == pytest.approx(1000 * 2 * 0.85)
    assert f["extra"]["spot"] == {"cloud": "aws", "campo": "aws_attributes", "availability": "SPOT_WITH_FALLBACK", "first_on_demand": 1,
                                  "validado": True}


def test_cascata_vm_some_com_serverless_e_encolhe_com_rightsizing():
    fs = [{"id": "s", "check_id": "C43", "economia_mensal": 100, "custo_ref": "vm:cluster:1", "custo_base_mensal": 200},
          {"id": "r", "check_id": "C04", "economia_mensal": 300, "custo_ref": "cluster:1", "custo_base_mensal": 1000},
          {"id": "t", "check_id": "C43", "economia_mensal": 100, "custo_ref": "vm:job:2", "custo_base_mensal": 200},
          {"id": "u", "check_id": "C34", "economia_mensal": 50, "custo_ref": "job:2", "custo_base_mensal": 500},
          {"id": "v", "check_id": "C43", "economia_mensal": 80, "custo_ref": "vm:job:3", "custo_base_mensal": 200}]
    cas = cascata(fs)
    assert cas["por_achado"]["s"] == pytest.approx(70), "spot sobre o tamanho já corrigido pelo C04 (-30%)"
    assert cas["por_achado"]["t"] == 0, "no serverless (C34) não há VM para o spot"
    assert cas["por_achado"]["v"] == 80 and cas["por_achado"]["r"] == 300
    assert cas["liquido"] <= cas["bruto"]


def test_cascata_nunca_passa_do_bruto_com_bases_diferentes():
    fs = [{"id": "a", "check_id": "C13", "economia_mensal": 200, "custo_ref": "cluster:1", "custo_base_mensal": 2000},
          {"id": "b", "check_id": "C04", "economia_mensal": 300, "custo_ref": "cluster:1", "custo_base_mensal": 1000}]
    cas = cascata(fs)
    assert cas["por_achado"]["b"] <= 300 and cas["liquido"] <= cas["bruto"]


# --------------------------------------------------------------------------- C44

def _c44(**kw):
    r = {"workspace_id": "111", "warehouse_id": "wh1", "warehouse_name": "wh-diretoria", "warehouse_type": "SERVERLESS",
         "warehouse_size": "LARGE", "min_clusters": 1, "max_clusters": 2, "tags": {"area": "financeiro"}, "consultas": 3000, "usuarios": 12,
         "p95_duracao_s": 4.0, "p95_fila_s": 0, "pct_com_fila": 0, "pct_com_spill": 0, "spill_gb": 0, "custo_usd": 6000,
         "diagnostico": "superdimensionado"}
    r.update(kw)
    return r


def test_c44_super_com_faixa_e_sub_sem_economia(cfg, th):
    import guides
    c = ctx(cfg, th)
    sql = render("c44_warehouse_dimensionamento.sql", cfg)
    assert "upper(replace(w.warehouse_size, '-', '_'))" in sql and "REAL_TIME" in sql
    sup, sub = checks4.C44().evaluate(c, {"c44_warehouse_dimensionamento.sql": [
        _c44(), _c44(warehouse_id="wh2", warehouse_size="SMALL", pct_com_fila=12.0, pct_com_spill=3.0, diagnostico="subdimensionado")]})
    assert sup["economia_mensal"] == pytest.approx(money(1800, 30, cfg)) and sup["extra"]["tamanho_proposto"] == "MEDIUM"
    ev = {e["k"]: e["v"] for e in sup["evidencia"]}
    assert ev["economia_max_mensal"] == pytest.approx(money(3000, 30, cfg)) and sup["custo_ref"] == "warehouse:wh1"
    assert sub["economia_mensal"] == 0 and sub["categoria"] == "performance" and sub["severidade"] == "alta"
    assert "max_num_clusters" in sub["resumo"]["pt-BR"] and "tamanho" in sub["resumo"]["pt-BR"]
    for f in (sup, sub):
        for lang in ("pt-BR", "en"):
            assert "system.query.history" in guides.render(f, lang, cfg)["markdown"]


# --------------------------------------------------------------------------- C39

def _perfil(**kw):
    r = {"workspace_id": "111", "workspace_name": "ws-x", "custo_usd": 1000, "frac_lote": 0.1, "frac_interativo": 0.1, "frac_bi": 0.1,
         "frac_apps_ia": 0.1, "usuarios": 2, "execucoes_agendadas": 0, "execucoes": 0}
    r.update(kw)
    return r


@pytest.mark.parametrize("perfil,esperado", [
    ({"workspace_name": "varejo-prod-ingestao"}, ("producao", "nome")),
    ({"workspace_name": "time-dev"}, ("desenvolvimento", "nome")),
    ({"workspace_name": "exploracao"}, ("sandbox", "nome")),
    ({"frac_apps_ia": 0.8}, ("ia_apps", "gasto")),
    ({"frac_bi": 0.7}, ("bi", "gasto")),
    ({"frac_lote": 0.7, "execucoes_agendadas": 90, "execucoes": 100}, ("producao", "gasto")),
    ({"frac_lote": 0.7, "execucoes_agendadas": 10, "execucoes": 100}, ("misto", "gasto")),
    ({"frac_interativo": 0.6, "usuarios": 9}, ("sandbox", "gasto")),
    ({"frac_interativo": 0.6, "usuarios": 2}, ("desenvolvimento", "gasto")),
])
def test_c39_classifica_pelo_nome_e_pelo_perfil(cfg, th, perfil, esperado):
    r = _perfil(**perfil)
    assert checks4.classificar(r, r["workspace_name"], th["C39"], cfg["padroes"]) == esperado


def test_c39_admin_prevalece_e_calibra_c03_c40_e_severidade(cfg, th):
    from rules import checks, run_rules
    from rules.engine import finding, tx as tx_
    cfg = {**cfg, "propositos": {"222": "producao"}}
    c = ctx(cfg, th)

    class Runner:
        def sql(self, statement, params=None, **kw):
            if "C39: perfil" in statement:
                return [_perfil(workspace_id="111", workspace_name="ws-a", frac_interativo=0.7),
                        _perfil(workspace_id="222", workspace_name="exploracao-sandbox", frac_interativo=0.7, usuarios=9)]
            return []

    res = run_rules(Runner(), c, [checks4.C39(), checks.C03()])
    assert res["status"]["C39"]["status"] == "ok" and res["findings"] == []
    assert c.propositos["111"]["proposito"] == "desenvolvimento" and c.propositos["111"]["fonte"] == "inferido"
    assert c.propositos["222"] == {**c.propositos["222"], "proposito": "producao", "sugerido": "sandbox", "fonte": "admin"}
    assert checks.limite_c03(c, "111") == th["C03"]["limite_dev_min"], "dev: auto-termination mais agressivo"
    assert checks.limite_c03(c, "222") == th["C03"]["limite_padrao_min"], "o admin disse produção, mesmo com 'sandbox' no nome"
    base = dict(categoria="engenharia", objeto_tipo="job", objeto_id="1", objeto_nome="j", titulo=tx_("t", "t"), resumo=tx_("r", "r"), evidencia=[])
    prod = finding(c, check_id="C14", severidade="media", ws="222", **base)
    dev = finding(c, check_id="C14", severidade="media", ws="111", **base)
    assert prod["severidade"] == "alta" and prod["extra"]["severidade_base"] == "media" and prod["workspace_proposito"] == "producao"
    assert dev["severidade"] == "media" and dev["workspace_proposito"] == "desenvolvimento"
    assert finding(c, check_id="C40", severidade="baixa", ws="111", **base)["severidade"] == "media"
    assert finding(c, check_id="C14", severidade="info", ws="222", **base)["severidade"] == "info"


def test_c39_editavel_no_admin_e_volta_ao_automatico(cfg, th):
    import config
    ed = config.editaveis(cfg, th, ["4100000000000101"])
    assert ed["propositos.4100000000000101"]["opcoes"][0] == "automatico"
    assert config.validar(cfg, th, "propositos.4100000000000105", "ia_apps") == "ia_apps"
    with pytest.raises(ValueError):
        config.validar(cfg, th, "propositos.4100000000000105", "qualquer")
    config.aplicar_ajuste(cfg, th, "propositos.4100000000000105", "ia_apps")
    assert cfg["propositos"] == {"4100000000000105": "ia_apps"} and config.valor_atual(cfg, th, "propositos.4100000000000105") == "ia_apps"
    config.aplicar_ajuste(cfg, th, "propositos.4100000000000105", "automatico")
    assert cfg["propositos"] == {} and config.valor_atual(cfg, th, "propositos.4100000000000105") == "automatico"


def test_workspace_expoe_proposito_admin_e_inferido(monkeypatch):
    import app as A
    monkeypatch.setitem(A.STATE, "propositos", {"sintetico": {"1": {"proposito": "sandbox", "sugerido": "sandbox"}}})
    monkeypatch.setitem(A.CFG, "propositos", {"2": "producao"})
    ws = [{"workspace_id": "1", "origens": ["sintetico"]}, {"workspace_id": "2", "origens": ["sintetico"]},
          {"workspace_id": "3", "origens": ["sintetico"]}]
    A._com_proposito(ws)
    assert [(w["proposito"], w["proposito_fonte"]) for w in ws] == [("sandbox", "inferido"), ("producao", "admin"), (None, None)]


def test_admin_lista_proposito_so_da_ultima_analise_e_confirmados(monkeypatch):
    import app as A
    from store import MemoryStore
    st = MemoryStore()
    st.save_scan({"scan_id": "s1", "fonte": "sintetico", "workspaces": ["1", "2"], "findings": [], "status": {}})
    monkeypatch.setattr(A, "STORE", st)
    monkeypatch.setitem(A.CFG, "propositos", {"9": "producao"})
    monkeypatch.setitem(A.STATE, "ws_por_fonte", {"sintetico": {str(i): {"workspace_id": str(i), "workspace_name": f"w{i}"} for i in range(1, 6)}})
    assert set(A._ws_conhecidos()) == {"1", "2", "9"}
