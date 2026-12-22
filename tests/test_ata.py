"""Análises da revisão de 25/11/2026 (C32 em diante e ajustes): regras com linhas de exemplo,
SQL sobre a camada de fontes e cascata."""

import json

import pytest

from rules import checks3
from rules.cascata import cascata
from rules.engine import money, render
from test_rules import ctx

SQL_ATA = ["c32_streaming_all_purpose.sql", "c38_inventario_compute.sql", "c13_sql_em_all_purpose.sql", "c33_guardrails_jobs.sql", "c34_serverless_jobs.sql", "c35_ingestao_streaming.sql", "c25_particionamento.sql"]


@pytest.mark.parametrize("name", SQL_ATA + ["c36_budget_area.sql"])
def test_sql_ata_so_le_a_camada_de_fontes(cfg, name):
    for origem, schema in (("sintetico", cfg["schema_fontes"]), ("real", cfg["schema_fontes_real"])):
        sql = render(name, cfg, origem)
        assert "system." not in sql and "{{" not in sql
        assert f"`{cfg['catalogo_app']}`.`{schema}`." in sql
        assert ":workspaces" in sql
        assert ":dias" in sql or name == "c36_budget_area.sql", "o C36 olha o mês corrente, não o período"


def _c32(**kw):
    r = {"workspace_id": "111", "cluster_id": "k-stream", "cluster_name": "ap-streams", "owned_by": "x", "worker_node_type": "n2-highmem-8",
         "driver_node_type": "n2-highmem-8", "workers_max": 4, "policy_id": "pol-1", "dbr_version": "15.4.x-scala2.12",
         "tags": {"area": "dados"}, "horas_ligado": 700, "fracao_ligado": 0.97, "cpu_media": 30, "notebooks_streaming": 5,
         "tabelas_streaming": 4, "exemplos_notebooks": ["n1", "n2", "n3", "n4", "n5"], "horas_job": 0, "sku_name": "PREMIUM_ALL_PURPOSE_COMPUTE",
         "dbu": 10000, "custo_dbu_usd": 5500, "usd_dbu_ap": 0.55, "usd_dbu_jobs": 0.15, "economia_dbu_usd": 4000}
    r.update(kw)
    return r


def test_c32_economia_pelo_preco_do_dbu_e_job_sugerido(cfg, th):
    f = checks3.C32().evaluate(ctx(cfg, th), {"c32_streaming_all_purpose.sql": [_c32()]})[0]
    assert f["economia_mensal"] == pytest.approx(money(4000, 30, cfg))
    assert f["custo_ref"] == "cluster:k-stream" and f["custo_base_mensal"] == pytest.approx(money(5500, 30, cfg))
    assert f["acao"] is None and f["recomendacao"] == "streaming_job_continuo" and f["area"] == "dados"
    job = json.loads(f["extra"]["job_json"])
    assert job["continuous"] == {"pause_status": "UNPAUSED"} and len(job["tasks"]) == 5
    assert {t["job_cluster_key"] for t in job["tasks"]} == {"streams"}
    assert job["job_clusters"][0]["new_cluster"]["node_type_id"] == "n2-highmem-8"
    assert job["job_clusters"][0]["new_cluster"]["policy_id"] == "pol-1"
    ev = {e["k"]: e["v"] for e in f["evidencia"]}
    assert ev["vcpus_cluster"] == 8 * 4 + 8


def test_c32_sem_preco_usa_a_razao_do_tier(cfg, th):
    c = ctx(cfg, th)
    f = checks3.C32().evaluate(c, {"c32_streaming_all_purpose.sql": [_c32(economia_dbu_usd=None, usd_dbu_ap=None, usd_dbu_jobs=None)]})[0]
    assert f["economia_mensal"] == pytest.approx(money(5500 * (1 - 0.15 / 0.55), 30, cfg), rel=1e-3)


def test_cascata_c32_e_c02_no_mesmo_cluster_contam_uma_vez(cfg, th):
    fs = [{"id": "a", "check_id": "C32", "economia_mensal": 800, "custo_ref": "cluster:1", "custo_base_mensal": 1100},
          {"id": "b", "check_id": "C02", "economia_mensal": 300, "custo_ref": "cluster:1", "custo_base_mensal": 1100},
          {"id": "c", "check_id": "C04", "economia_mensal": 330, "custo_ref": "cluster:1", "custo_base_mensal": 1100}]
    c = cascata(fs)
    assert c["por_achado"]["a"] == 800 and c["por_achado"].get("b", 0) == 0
    # O C04 atua sobre os 300 que sobram depois do C32 (30% de redução).
    assert c["por_achado"]["c"] == pytest.approx(90) and c["liquido"] == pytest.approx(890)


def test_c38_inventario_informativo_com_tamanho_e_custo(cfg, th):
    from rules import COLUNAS_INVENTARIO, inventario, run_rules
    c = ctx(cfg, th)
    rows = [{"workspace_id": "111", "cluster_id": "k1", "cluster_name": "ap", "cluster_source": "UI", "owned_by": "x",
             "driver_node_type": "n2-standard-8", "worker_node_type": "n2-standard-4", "worker_count": None, "min_autoscale_workers": 2,
             "max_autoscale_workers": 8, "auto_termination_minutes": 60, "dbr_version": "15.4", "data_security_mode": "USER_ISOLATION",
             "policy_id": "p1", "tags": {"area": "dados"}, "horas_ligado": 300, "cpu_media": 20, "cpu_p95": 50, "mem_media": 40,
             "workers_vistos": 5, "jobs": 3, "exemplos_jobs": [1, 2, 3], "custo_dbu_usd": 1000},
            {"workspace_id": "111", "cluster_id": "job-1", "cluster_name": None, "cluster_source": "JOB", "worker_count": 4,
             "custo_dbu_usd": 80}]
    inv = inventario(c, rows)
    assert inv[0]["tipo"] == "all-purpose" and inv[0]["workers"] == "2-8" and inv[0]["area"] == "dados"
    assert inv[0]["custo_dbu_mensal"] == pytest.approx(money(1000, 30, cfg)) and inv[0]["exemplos_jobs"] == ["1", "2", "3"]
    assert inv[1]["tipo"] == "job" and inv[1]["workers"] == "4" and inv[1]["cluster"] == "job-1"
    assert set(COLUNAS_INVENTARIO) <= set(inv[0])

    class Runner:
        def sql(self, statement, params=None):
            return rows if "c38" in statement.lower() or "inventário" in statement else []

    res = run_rules(Runner(), c, [checks3.C38()])
    assert res["findings"] == [] and res["status"]["C38"]["linhas"] == 2


def test_c06_media_frequencia_cara_usa_a_primeira_cadencia_que_reduz(cfg, th):
    from rules import checks2
    sql = render("c06_frequencia.sql", cfg)
    assert ":execucoes_min_caro" in sql and ":custo_minimo_usd" in sql
    p = checks2.C06().params(ctx(cfg, th))
    assert p["execucoes_min_caro"] == 12 and isinstance(p["custo_minimo_usd"], float)
    r = {"workspace_id": "111", "job_id": "50", "name": "agg_50min", "deployment_kind": None, "trigger_type": "PERIODIC",
         "execucoes_dia": 29, "horas_dia": 8.7, "custo_direto_usd": 900, "custo_ap_usd": 0}
    f = checks2.C06().evaluate(ctx(cfg, th), {"c06_frequencia.sql": [r]})[0]
    # 29 -> 24 por dia não reduz com a partida; a economia vem da cadência de 120 min.
    assert f["extra"]["cadencia_alvo_min"] == 120 and f["extra"]["media_frequencia"]
    assert f["economia_mensal"] > 0 and "50 min" in f["titulo"]["pt-BR"] and "C19" in f["resumo"]["pt-BR"]
    alta = checks2.C06().evaluate(ctx(cfg, th), {"c06_frequencia.sql": [{**r, "execucoes_dia": 288, "horas_dia": 12}]})[0]
    assert alta["extra"]["cadencia_alvo_min"] == 30 and not alta["extra"]["media_frequencia"]


def _c13(**kw):
    r = {"workspace_id": "111", "cluster_id": "k-sql", "cluster_name": "ap-analistas", "owned_by": "x", "policy_id": None,
         "worker_node_type": "n2-standard-4", "driver_node_type": "n2-standard-4", "workers_min": 1, "tags": {},
         "comandos": 500, "usuarios": 4, "usuarios_sql": 4, "usuarios_so_sql": 3, "exemplos_so_sql": ["a@x", "b@x", "c@x"],
         "horas_exec": 20, "horas_exec_sql": 19, "fracao_sql": 0.95, "horas_ativas_sql": 50, "horas_ligado": 720, "custo_dbu_usd": 3000}
    r.update(kw)
    return r


def test_c13_conta_inteira_dbu_mais_vm_contra_o_warehouse(cfg, th):
    c = ctx(cfg, th)
    c.precos["PREMIUM_SERVERLESS_SQL_COMPUTE"] = 0.70
    f = checks3.C13().evaluate(c, {"c13_sql_em_all_purpose.sql": [_c13()]})[0]
    vm = c.adapter.preco_vm("n2-standard-4", cfg.get("regiao", "")) * 720 * 2
    wh = 50 * 1.2 * 12 * 0.70
    assert f["economia_mensal"] == pytest.approx(money(3000 + vm - wh, 30, cfg), rel=1e-3)
    assert f["extra"]["modo"] == "substituir" and f["custo_ref"] == "cluster:k-sql" and f["acao"] is None
    # Só parte dos usuários é só SQL: reduzir o cluster, economia central menor que o máximo da faixa.
    p = checks3.C13().evaluate(c, {"c13_sql_em_all_purpose.sql": [_c13(fracao_sql=0.6)]})[0]
    ev = {e["k"]: e["v"] for e in p["evidencia"]}
    assert p["extra"]["modo"] == "reduzir" and p["confianca"] == "baixa"
    assert 0 < p["economia_mensal"] < ev["economia_max_mensal"]
    # Warehouse mais caro que o cluster: o achado fica, sem economia.
    caro = checks3.C13().evaluate(c, {"c13_sql_em_all_purpose.sql": [_c13(horas_ativas_sql=5000)]})[0]
    assert caro["economia_mensal"] == 0 and caro["severidade"] == "baixa"


def test_c13_vm_medida_tem_precedencia(cfg, th):
    c = ctx(cfg, th)
    c.vm_cluster["k-sql"] = 123.0
    f = checks3.C13().evaluate(c, {"c13_sql_em_all_purpose.sql": [_c13()]})[0]
    assert f["extra"]["fonte_vm"] == "cloud_infra_cost"
    assert {e["k"]: e["v"] for e in f["evidencia"]}["custo_vm_mensal"] == pytest.approx(money(123, 30, cfg))


def _c33(**kw):
    r = {"workspace_id": "111", "job_id": "77", "name": "relatorio_auto", "creator_user_name": "dono@x", "run_as_user_name": "dono@x",
         "deployment_kind": None, "trigger_type": "CRON", "tags": {"area": "vendas"}, "area": "vendas", "timeout_seconds": 0,
         "tem_regra_duracao": False, "tarefas": 1, "tarefas_sem_timeout": 1, "execucoes": 60, "horas_p50": 0.75, "horas_max": 10,
         "execucoes_longas": 4, "horas_total": 85, "horas_excesso": 30, "workers_max": 24, "tipo_no": "n2-highmem-16",
         "custo_usd": 1700, "run_mais_cara": None, "sem_guard_rail": True, "execucao_anomala": True, "cluster_grande": True}
    r.update(kw)
    return r


def test_c33_custo_em_risco_sem_economia_e_sugestoes(cfg, th):
    f = checks3.C33().evaluate(ctx(cfg, th), {"c33_guardrails_jobs.sql": [_c33()]})[0]
    ev = {e["k"]: e["v"] for e in f["evidencia"]}
    assert f["economia_mensal"] == 0 and f["acao"] is None and f["recomendacao"] == "guard_rails_job"
    assert ev["custo_em_risco_mensal"] == pytest.approx(money(1700 * 30 / 85, 30, cfg))
    job = json.loads(f["extra"]["job_json"])
    regra = job["health"]["rules"][0]
    # 3 × mediana de 0,75 h = 135 min, arredondado para cima em 10 min (140), e timeout no dobro.
    assert regra["metric"] == "RUN_DURATION_SECONDS" and regra["value"] == 8400 and job["timeout_seconds"] == 16800
    pol = json.loads(f["extra"]["policy_json"])
    assert pol["autoscale.max_workers"]["maxValue"] == 24, "a policy do autoatendimento não fica abaixo do que o próprio job usa"
    assert pol[f"custom_tags.{cfg['tag_chargeback']['chave']}"]["values"] == cfg["tag_chargeback"]["valores"]
    assert f["area"] == "vendas" and f["categoria"] == "governanca"


def test_c33_continuo_nao_conta_como_duracao_anomala(cfg, th):
    f = checks3.C33().evaluate(ctx(cfg, th), {"c33_guardrails_jobs.sql": [_c33(trigger_type="CONTINUOUS", horas_excesso=0)]})[0]
    assert not f["extra"]["anomala"] and f["extra"]["cluster_grande"]
    assert "execução de" not in f["resumo"]["pt-BR"]


def test_contrato_tem_as_colunas_de_guard_rail():
    from sources import CONTRATO
    assert {"timeout_seconds", "health_rules"} <= set(CONTRATO["jobs"]) and "timeout_seconds" in CONTRATO["job_tasks"]


def test_c02_recorte_por_policy_e_area(cfg, th):
    from rules import checks
    sql = render("c02_producao_all_purpose.sql", cfg)
    assert "policy_id" in sql and "tags[:tag_chave] AS area" in sql
    base = {"workspace_id": "111", "owned_by": "x", "jobs_distintos": 2, "execucoes_jobs": 100, "execucoes_externas": 0,
            "dags_externos": 0, "horas_jobs": 100, "horas_externas": 0, "horas_ligado": 700, "dias_observados": 30, "custo_cluster_usd": 3000}
    rows = {"c02_producao_all_purpose.sql": [
        {**base, "cluster_id": "a", "cluster_name": "wf-1", "policy_id": "pol-workflows-x", "area": "vendas"},
        {**base, "cluster_id": "b", "cluster_name": "wf-2", "policy_id": "pol-workflows-x", "area": "vendas"},
        {**base, "cluster_id": "c", "cluster_name": "prod", "policy_id": "pol-prod", "area": None}]}
    c = ctx(cfg, th)
    fs = checks.C02().evaluate(c, rows)
    assert {f["objeto_id"]: f["area"] for f in fs} == {"a": "vendas", "b": "vendas", "c": None}
    assert fs[0]["extra"]["policy_workflows"]
    rec = checks.recorte_c02(fs, cfg)
    wf = next(g for g in rec if g["policy_id"] == "pol-workflows-x")
    assert wf["workflows"] and wf["clusters"] == 2 and wf["jobs"] == 4
    assert wf["economia_mensal"] == pytest.approx(sum(f["economia_mensal"] for f in fs if f["objeto_id"] in "ab"))
    # Nome da policy vindo da API tem precedência sobre o id para o padrão de workflows.
    fs[2]["extra"]["policy_nome"] = "Workflows - autoatendimento"
    assert next(g for g in checks.recorte_c02(fs, cfg) if g["policy_id"] == "pol-prod")["workflows"]


def _c34(**kw):
    r = {"workspace_id": "111", "job_id": "88", "name": "etl_curto", "tags": {}, "deployment_kind": None, "execucoes": 600,
         "dbu": 1000, "custo_dbu_usd": 150, "horas_cluster": 90, "horas_tarefa": 40, "fracao_sem_tarefa": 0.55,
         "min_cluster_por_execucao": 9, "cpu_p50": 15, "worker_node_type": "n2-standard-8", "workers": 2, "precisa_rede_privada": False}
    r.update(kw)
    return r


def test_c34_faixa_pelos_sinais_e_trava_de_rede_privada(cfg, th):
    c = ctx(cfg, th)
    t = th["C34"]
    f = checks3.C34().evaluate(c, {"c34_serverless_jobs.sql": [_c34()]})[0]
    vm = c.adapter.preco_vm("n2-standard-8", cfg.get("regiao", "")) * 90 * 3
    r = _c34()
    classic = 150 + c.nuvem(vm)
    sls = 150 * (0.35 / 0.15) * (1 - min(r["fracao_sem_tarefa"], 0.9))   # ponto de equilíbrio com o preço serverless do tier
    ponto = 1 - sls / classic
    assert f["extra"]["ponto"] == pytest.approx(round(ponto, 2), abs=0.01) and f["confianca"] == "baixa"
    assert f["economia_mensal"] == pytest.approx(money(max(0.0, ponto) * classic, 30, cfg), rel=2e-2)
    ev = {e["k"]: e["v"] for e in f["evidencia"]}
    assert ev["faixa_min_mensal"] < 0 < ev["faixa_max_mensal"]
    um = checks3.C34().evaluate(c, {"c34_serverless_jobs.sql": [_c34(fracao_sem_tarefa=0.1, min_cluster_por_execucao=40)]})[0]
    assert um["economia_mensal"] == 0, "com um sinal só, o ponto central fica negativo e não conta economia"
    bloq = checks3.C34().evaluate(c, {"c34_serverless_jobs.sql": [_c34(precisa_rede_privada=True)]})[0]
    assert bloq["economia_mensal"] == 0 and bloq["severidade"] == "info" and bloq["travas"][0]["k"] == "rede_privada"


def test_c34_padroes_vazios_nao_bloqueiam_tudo(cfg, th):
    c = ctx({**cfg, "padroes": {**cfg["padroes"], "regex_rede_privada": "", "tag_rede_privada": ""}}, th)
    p = checks3.C34().params(c)
    assert p["regex_rede_privada"] == "^$" and p["tag_rede_privada"] == ""
    assert "coalesce(j.name RLIKE :regex_rede_privada" in render("c34_serverless_jobs.sql", cfg)


def _c36(**kw):
    r = {"area": "marketing", "workspace_principal": "111", "workspaces": 2, "mtd_usd": 3000, "mtd_serverless_usd": 1000,
         "serverless_sem_policy_usd": 500, "dias_decorridos": 20, "dias_mes": 30}
    r.update(kw)
    return r


def test_c36_orcamento_na_moeda_projecao_e_serverless_sem_policy(cfg, th):
    c = ctx({**cfg, "orcamentos": {"marketing": 20000, "dados": 1e9}, "desconto": 0.0, "cambio": 5.0}, th)
    out = {f["objeto_id"]: f for f in checks3.C36().evaluate(c, {"c36_budget_area.sql": [
        _c36(), _c36(area="dados", mtd_usd=100, mtd_serverless_usd=0, serverless_sem_policy_usd=0),
        _c36(area="(sem tag)", mtd_usd=900, mtd_serverless_usd=100, serverless_sem_policy_usd=100)]})}
    f = out["marketing"]
    ev = {e["k"]: e["v"] for e in f["evidencia"]}
    # 3000 USD × 5 = 15.000 no mês até o dia 20; projeção 22.500 (113% de 20.000): alerta, ainda sem estouro.
    assert ev["gasto_mes"] == 15000 and ev["projecao_mes"] == 22500 and ev["projecao_orcamento"] == 112
    assert f["severidade"] == "media" and f["economia_mensal"] == 0 and f["area"] == "marketing"
    assert "50%" in f["resumo"]["pt-BR"] and "não é recurso nativo" in f["resumo"]["pt-BR"]
    assert "dados" not in out, "abaixo do orçamento não vira achado"
    assert out["(sem tag)"]["severidade"] == "baixa" and "budget policy" in out["(sem tag)"]["resumo"]["pt-BR"], \
        "serverless sem policy (que cai em sem tag) vira achado de governança da conta"
    estouro = checks3.C36().evaluate(c, {"c36_budget_area.sql": [_c36(mtd_usd=5000)]})[0]
    assert estouro["severidade"] == "alta"


def test_admin_edita_orcamento_por_area(cfg, th):
    import copy

    import config
    c = copy.deepcopy(cfg)
    ed = config.editaveis(c, th)
    assert "orcamentos.marketing" in ed and ed["orcamentos.marketing"]["tipo"] == "numero"
    v = config.validar(c, th, "orcamentos.marketing", "25000")
    config.aplicar_ajuste(c, th, "orcamentos.marketing", v)
    assert c["orcamentos"]["marketing"] == 25000
    with pytest.raises(ValueError):
        config.validar(c, th, "orcamentos.marketing", -1)


def test_c35_tres_colunas_sem_economia(cfg, th):
    c = ctx(cfg, th)
    c.precos["PREMIUM_JOBS_SERVERLESS_COMPUTE"] = 0.35
    rows = {"c35_ingestao_streaming.sql": [
        {"workspace_id": "111", "tabela": "cat.bronze.pedidos", "produtor_tipo": "JOB", "produtor_id": "1", "tipo_fonte": "TABLE",
         "escritas_dia": 288, "gb_dia": 10, "gb_atual": 300, "tabelas_do_produtor": 2, "custo_produtor_rateado_usd": 2000,
         "usd_dbu_serverless": 0.35, "zerobus_simulado_usd": 15},
        {"workspace_id": "111", "tabela": "cat.bronze.ext", "produtor_tipo": "NOTEBOOK", "produtor_id": "nb", "tipo_fonte": "TABLE",
         "escritas_dia": 96, "gb_dia": None, "gb_atual": None, "tabelas_do_produtor": 1, "custo_produtor_rateado_usd": None,
         "usd_dbu_serverless": 0.35, "zerobus_simulado_usd": None}]}
    out = {f["objeto_id"]: f for f in checks3.C35().evaluate(c, rows)}
    f = out["cat.bronze.pedidos"]
    assert f["economia_mensal"] == 0 and f["severidade"] == "info"
    assert f["extra"]["colunas_usd"]["zerobus"] == pytest.approx(10 * 30 * th["C35"]["dbu_por_gb"] * 0.35, rel=1e-3)
    assert f["extra"]["colunas_usd"]["atual"] == pytest.approx(2000)
    assert "Kafka e Debezium estão zerados" in f["resumo"]["pt-BR"]
    sem = out["cat.bronze.ext"]
    assert sem["extra"]["gb_dia"] is None and "Sem GB/dia" in sem["resumo"]["pt-BR"] and "C32" in sem["resumo"]["pt-BR"]
    sql = render("c35_ingestao_streaming.sql", cfg)
    assert ":regex_camada_ingestao" in sql and "rateio" in sql


def test_c25_particionamento_pequeno_qualitativo(cfg, th):
    rows = {"c25_particionamento.sql": [
        {"tabela": "cat.silver.vendas", "colunas_particao": ["data_venda"], "gb": 3.2, "arquivos": 120, "mb_por_arquivo": 26.8, "leituras": 500},
        {"tabela": "cat.gold.margem", "colunas_particao": ["loja"], "gb": 0.4, "arquivos": 2400, "mb_por_arquivo": 0.2, "leituras": 0}]}
    out = {f["objeto_id"]: f for f in checks3.C25().evaluate(ctx(cfg, th), rows)}
    assert out["cat.silver.vendas"]["severidade"] == "media" and out["cat.silver.vendas"]["economia_mensal"] == 0
    assert out["cat.gold.margem"]["extra"]["pequena"] and "pequena demais" in out["cat.gold.margem"]["titulo"]["pt-BR"]
    import guides
    md = guides.render(out["cat.silver.vendas"], "pt-BR", cfg)["markdown"]
    assert "CLUSTER BY (data_venda)" in md and "OPTIMIZE cat.silver.vendas FULL" in md
    from sources import CONTRATO, SYSTEM
    assert SYSTEM["information_schema_columns"] == "system.information_schema.columns" and "partition_index" in CONTRATO["information_schema_columns"]


def test_c19_custo_unico_do_reprocessamento_e_payback(cfg, th):
    from rules import checks2
    base = {"workspace_id": "111", "job_id": "1", "name": "medalhao", "trigger_type": "CRON", "usa_all_purpose": 1, "horas_30d": 300,
            "falhas": 3, "tarefas": 4, "com_dependencia": 3, "tabelas_alvo": 2, "gb_alvo": 1000, "gb_crescimento": 600, "custo_usd": 3000}
    f = checks2.C19().evaluate(ctx(cfg, th), {"c19_sdp.sql": [base]})[0]
    rep = f["extra"]["reprocessamento"]
    # 600 GB em 300 h de tarefa = 2 GB/h < premissa ÷ 10: usa a premissa (50 GB/h); custo/h = 3000 ÷ 300 = 10 USD.
    assert not rep["medido"] and rep["gb_h"] == th["C19"]["gb_por_hora_padrao"]
    assert rep["custo_unico"] == pytest.approx(money(1000 / 50 * 10, 30, cfg))
    meses = [c["meses"] for c in rep["payback"]]
    assert meses[0] == pytest.approx(rep["custo_unico"] / (money(3000, 30, cfg) * 0.1))
    assert f["economia_mensal"] == 0 and "fatia" in f["resumo"]["pt-BR"]
    medido = checks2.C19().evaluate(ctx(cfg, th), {"c19_sdp.sql": [{**base, "gb_crescimento": 6000}]})[0]["extra"]["reprocessamento"]
    assert medido["medido"] and medido["gb_h"] == 20
    sem = checks2.C19().evaluate(ctx(cfg, th), {"c19_sdp.sql": [{**base, "gb_alvo": None}]})[0]
    assert sem["extra"]["reprocessamento"]["custo_unico"] == 0 and "Reprocessar" not in sem["resumo"]["pt-BR"]


def test_check_desligado_por_origem_nao_roda(cfg, th):
    from rules import run_rules

    class Runner:
        def sql(self, statement, params=None, **kw):
            raise AssertionError("não deveria consultar")

    c = ctx({**cfg, "checks_desligados": {"sintetico": ["C25"]}}, th)
    res = run_rules(Runner(), c, [checks3.C25()])
    assert res["status"]["C25"]["status"] == "desligado" and res["findings"] == []
    assert checks3.C25.timeout_s == 600


def test_precos_reais_substituem_desconto_e_vm_quando_existem(cfg, th):
    from rules.engine import precos_reais

    class Runner:
        def __init__(self, contrato, vm):
            self.contrato, self.vm = contrato, vm

        def sql(self, statement, params=None, **kw):
            if "account_prices" in statement:
                return [self.contrato]
            if "cloud_infra_cost" in statement:
                return self.vm
            return []

    c = ctx({**cfg, "desconto": 0.1}, th)
    st = precos_reais(Runner({"lista_usd": 1000, "lista_coberta_usd": 800, "contrato_usd": 600, "linhas_contrato": 40,
                              "skus_contrato": 3}, [{"cluster_id": "k1", "custo_usd": 55.5}]), c)
    assert st["fonte_desconto"] == "account_prices" and c.cfg["desconto"] == 0.25 and st["cobertura"] == 0.8
    assert c.vm_cluster == {"k1": 55.5} and st["fonte_vm"] == "cloud_infra_cost"
    assert money(100, 30, c.cfg) == pytest.approx(100 * 0.75 * cfg["cambio"])
    vazio = ctx({**cfg, "desconto": 0.1}, th)
    st = precos_reais(Runner({"lista_usd": 1000, "lista_coberta_usd": None, "contrato_usd": None, "linhas_contrato": 0}, []), vazio)
    assert st["fonte_desconto"] == "parametro" and vazio.cfg["desconto"] == 0.1 and vazio.vm_cluster == {}

    class Falha:
        def sql(self, statement, params=None, **kw):
            raise RuntimeError("[TABLE_OR_VIEW_NOT_FOUND] cloud_infra_cost")

    st = precos_reais(Falha(), vazio)
    assert st["status"] == "ok" and st["fonte_desconto"] == "parametro" and "erro_vm" in st
