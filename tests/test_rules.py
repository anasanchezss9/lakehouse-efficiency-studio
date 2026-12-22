"""Regras: SQL renderizado sobre a camada de fontes e decisões em Python com linhas de exemplo."""

import re

import pytest

import adapters
import rules
from rules import checks
from rules.engine import Ctx, money, render

WS = {"111": {"workspace_name": "varejo-prod-ingestao", "workspace_url": "https://ws1"},
      "222": {"workspace_name": "exploracao-sandbox", "workspace_url": "https://ws2"}}


def ctx(cfg, th):
    c = Ctx(cfg, th, adapters.para("gcp"), WS, 30)
    c.precos = {"PREMIUM_ALL_PURPOSE_COMPUTE": 0.55, "PREMIUM_JOBS_COMPUTE": 0.15}
    return c


@pytest.mark.parametrize("name", ["c01_gasto.sql", "c02_producao_all_purpose.sql", "c03_auto_termination.sql",
                                  "c07_tabelas.sql", "c10_sem_tag.sql", "c14_jobs_falhando.sql", "precos.sql",
                                  "workspaces.sql"])
def test_sql_usa_so_a_camada_de_fontes(cfg, name):
    sql = render(name, cfg)
    assert "system." not in sql, "regras nunca leem system.* direto"
    assert f"`{cfg['catalogo_app']}`.`{cfg['schema_fontes']}`." in sql
    if name not in ("precos.sql", "workspaces.sql"):
        assert ":workspaces" in sql and ":dias" in sql


def test_workspaces_validados():
    assert rules.validate_workspaces(["123", " 456 "]) == ["123", "456"]
    with pytest.raises(ValueError):
        rules.validate_workspaces(["1; DROP TABLE x"])
    with pytest.raises(ValueError):
        rules.validate_workspaces([])


def test_money_aplica_desconto_cambio_e_mes(cfg):
    cfg = {**cfg, "desconto": 0.2, "cambio": 5.0}
    assert money(100, 30, cfg) == 400.0
    assert money(100, 15, cfg) == 800.0


def test_c03_limite_por_tipo_de_workspace(cfg, th):
    rows = {"c03_auto_termination.sql": [
        {"workspace_id": "111", "cluster_id": "a", "cluster_name": "ap-prod", "owned_by": "x", "auto_termination_minutes": 0,
         "horas_ligado": 720, "horas_ociosas": 400, "custo_usd": 7200, "tags": {}, "dias_observados": 30},
        {"workspace_id": "111", "cluster_id": "b", "cluster_name": "ap-ok", "owned_by": "x", "auto_termination_minutes": 45,
         "horas_ligado": 100, "horas_ociosas": 10, "custo_usd": 100, "tags": {}, "dias_observados": 30},
        {"workspace_id": "222", "cluster_id": "c", "cluster_name": "ap-sandbox", "owned_by": "x", "auto_termination_minutes": 45,
         "horas_ligado": 100, "horas_ociosas": 50, "custo_usd": 100, "tags": {"ManagedBy": "terraform"}, "dias_observados": 30},
    ]}
    out = {f["objeto_id"]: f for f in checks.C03().evaluate(ctx(cfg, th), rows)}
    assert set(out) == {"a", "c"}  # 45 min passa em prod (limite 60), não em sandbox (limite 30)
    assert out["a"]["acao"] == {"tipo": "definir_auto_termination", "params": {"minutos": 60, "atual": 0}}
    assert out["c"]["acao"]["params"]["minutos"] == 30
    assert out["c"]["travas"][0]["k"] == "terraform"
    assert "ap-sandbox está com auto-termination de 45 min e ficou" in out["c"]["resumo"]["pt-BR"]
    assert "ap-prod está sem auto-termination" in out["a"]["resumo"]["pt-BR"] and out["c"]["titulo"]["pt-BR"] == "ap-sandbox: auto-termination de 45 min"
    # economia = 80% das horas ociosas × custo/hora (10 USD/h) -> 3200 USD/30d
    assert out["a"]["economia_mensal"] == pytest.approx(money(3200, 30, cfg))


def test_c02_atribui_pelo_cluster_e_marca_submit_run(cfg, th):
    rows = {"c02_producao_all_purpose.sql": [
        {"workspace_id": "111", "cluster_id": "k1", "cluster_name": "ap-ingestao", "owned_by": "x", "jobs_distintos": 4,
         "execucoes_jobs": 120, "execucoes_externas": 30, "dags_externos": 2, "horas_jobs": 300, "horas_externas": 60,
         "exemplos_jobs": ["1", "2"], "exemplos_dags": ["dag_vendas"], "horas_ligado": 720, "dias_observados": 30,
         "custo_cluster_usd": 10000},
        {"workspace_id": "111", "cluster_id": "k2", "cluster_name": "ap-pouco", "owned_by": "x", "jobs_distintos": 1,
         "execucoes_jobs": 2, "execucoes_externas": 0, "dags_externos": 0, "horas_jobs": 0.5, "horas_externas": 0,
         "horas_ligado": 10, "dias_observados": 3, "custo_cluster_usd": 50},
    ]}
    out = checks.C02().evaluate(ctx(cfg, th), rows)
    assert [f["objeto_id"] for f in out] == ["k1"]
    f = out[0]
    razao = 0.15 / 0.55
    # 360 h de tarefa em 720 h ligado, 150 execuções de ~144 min: job cluster por execução, que paga 6 min de partida em cada.
    custo_h = 10000 / 720
    assert f["extra"]["caminho"] == "job_cluster"
    assert f["economia_mensal"] == pytest.approx(money(custo_h * (360 * (1 - razao) - razao * 150 * 6 / 60), 30, cfg), rel=1e-3)
    assert f["travas"][0]["k"] == "submit_run"
    assert f["acao"] is None and f["recomendacao"] == "migrar_job_compute"


def _c14_row(**kw):
    base = {"workspace_id": "111", "job_id": "99", "name": "job_falha", "trigger_type": "CRON", "paused": False, "tags": {},
            "deployment_kind": None, "creator_user_name": "dono@x", "run_as_user_name": "dono@x", "execucoes": 120,
            "sucessos": 0, "pct_sucesso": 0, "ultimo_resultado": "FAILED", "ultimo_codigo": "RUN_EXECUTION_ERROR",
            "custo_usd": 300}
    base.update(kw)
    return base


def test_c14_nivel1_vira_acao_pausar_e_respeita_travas(cfg, th):
    c = ctx(cfg, th)
    rows = {"c14_jobs_falhando.sql": [
        _c14_row(job_id="1"),
        _c14_row(job_id="2", deployment_kind="BUNDLE"),
        _c14_row(job_id="3", paused=True, tags={"les-pausado": "2026-11-20"}),
        _c14_row(job_id="4", execucoes=3),
        _c14_row(job_id="5", pct_sucesso=30, sucessos=36, ultimo_resultado="SUCCEEDED"),
        _c14_row(job_id="6", trigger_type=None),
    ]}
    out = {f["objeto_id"]: f for f in checks.C14().evaluate(c, rows)}
    assert set(out) == {"1", "2", "5", "6"}  # pausado pelo app e amostra pequena saem
    assert out["1"]["acao"]["tipo"] == "pausar_job" and not out["1"]["travas"]
    assert out["2"]["travas"][0]["k"] == "bundle"
    assert out["5"]["acao"] is None and out["5"]["extra"]["nivel"] == 2
    assert out["6"]["travas"][0]["k"] == "sem_agendamento"
    assert "agendado" not in out["6"]["titulo"]["pt-BR"] and "agendado" in out["1"]["titulo"]["pt-BR"]


def test_c14_cancelamento_pelo_usuario_nao_conta_como_falha():
    import os
    from rules.engine import SQL_DIR
    with open(os.path.join(SQL_DIR, "c14_jobs_falhando.sql")) as fh:
        fim = fh.read().split("fim AS (")[1].split("ultimo_ok AS")[0]
    assert "IN ('SUCCEEDED', 'FAILED', 'ERROR', 'TIMED_OUT')" in fim, \
        "cancelada (inclusive reinício manual de job contínuo), pulada e bloqueada não são falha"


def test_c14_um_sucesso_em_300_nao_e_100_por_cento_de_falha(cfg, th):
    rows = {"c14_jobs_falhando.sql": [_c14_row(job_id="quase", execucoes=300, sucessos=1, pct_sucesso=0)]}
    f = checks.C14().evaluate(ctx(cfg, th), rows)[0]
    assert "100%" not in f["titulo"]["pt-BR"] and f["acao"] is None


def test_razao_jobs_ap_sem_jobs_light(cfg, th):
    c = ctx(cfg, th)
    c.tier = "ENTERPRISE"
    c.precos = {"ENTERPRISE_ALL_PURPOSE_COMPUTE": 0.65, "ENTERPRISE_JOBS_COMPUTE": 0.20, "ENTERPRISE_JOBS_LIGHT_COMPUTE": 0.13}
    c.adapter = adapters.para("gcp")
    assert c.razao_jobs_ap() == pytest.approx(0.20 / 0.65, rel=1e-3)


def test_c10_por_workspace_e_por_recurso(cfg, th):
    rows = {"c10_sem_tag.sql": [
        {"workspace_id": "111", "tipo": "job", "recurso": "10", "sem_tag": True, "nome": "job_a", "deployment_kind": None,
         "cluster_source": None, "produto": "JOBS", "custo_usd": 500},
        {"workspace_id": "111", "tipo": "cluster", "recurso": "c1", "sem_tag": True, "nome": "ap", "deployment_kind": None,
         "cluster_source": "UI", "produto": "ALL_PURPOSE", "custo_usd": 300},
        {"workspace_id": "111", "tipo": "job", "recurso": "11", "sem_tag": True, "nome": "job_bundle", "deployment_kind": "BUNDLE",
         "cluster_source": None, "produto": "JOBS", "custo_usd": 200},
        {"workspace_id": "111", "tipo": "job", "recurso": "12", "sem_tag": False, "nome": "ok", "deployment_kind": None,
         "cluster_source": None, "produto": "JOBS", "custo_usd": 1000},
    ]}
    out = checks.C10().evaluate(ctx(cfg, th), rows)
    ws = [f for f in out if f["objeto_tipo"] == "workspace"][0]
    assert ws["evidencia"][0]["v"] == 50.0
    rec = {f["objeto_id"]: f for f in out if f["objeto_tipo"] != "workspace"}
    assert rec["10"]["acao"]["tipo"] == "aplicar_tag"
    assert rec["10"]["acao"]["params"]["valores_permitidos"] == cfg["tag_chargeback"]["valores"]
    assert rec["11"]["travas"][0]["k"] == "bundle"


def test_c07_c08_frequencia_e_escrita_sem_leitura(cfg, th):
    base = {"workspace_id": "111", "produtor_tipo": "JOB", "produtor_id": "7", "produtor_nome": "stream_vendas",
            "ultima_escrita": None, "ultima_leitura": None, "leitores_distintos": 0, "ativos_bi_e_genie": 0,
            "pipelines_consumidores": 0, "custo_produtor_usd": 9000, "tabelas_do_produtor": 3}
    rows = {"c07_tabelas.sql": [
        {**base, "tabela": "cat.gold.vendas_5min", "escritas_janela": 25920, "escritas_periodo": 8640, "dias_com_escrita": 90,
         "leituras_janela": 360, "leituras_periodo": 120},
        {**base, "tabela": "cat.silver.nao_lida", "escritas_janela": 90, "escritas_periodo": 30, "dias_com_escrita": 90,
         "leituras_janela": 0, "leituras_periodo": 0},
        {**base, "tabela": "cat.gold.muito_lida", "escritas_janela": 90, "escritas_periodo": 30, "dias_com_escrita": 90,
         "leituras_janela": 9000, "leituras_periodo": 3000},
    ]}
    out = {f["objeto_id"]: f for f in checks.C07().evaluate(ctx(cfg, th), rows)}
    assert out["cat.gold.vendas_5min"]["check_id"] == "C22"  # 288 escritas/dia e 4 leituras/dia: streaming
    assert out["cat.silver.nao_lida"]["check_id"] == "C08"
    assert out["cat.silver.nao_lida"]["acao"]["tipo"] == "quarentena_tabela"
    assert "cat.gold.muito_lida" not in out
    t = rules.tabelas_analise(ctx(cfg, th), rows["c07_tabelas.sql"])[0]
    assert t["escritas_dia"] == 288 and t["leituras_dia"] == 4
    assert t["custo_mensal_60min"] < t["custo_mensal_30min"] < t["custo_mensal"]
    # Cascata: com o produtor todo em all-purpose, a economia de frequência conta só o que sobra após o C02.
    sem_ap = out["cat.gold.vendas_5min"]["economia_mensal"]
    rows["c07_tabelas.sql"][0]["custo_produtor_ap_usd"] = 9000
    com_ap = {f["objeto_id"]: f for f in checks.C07().evaluate(ctx(cfg, th), rows)}["cat.gold.vendas_5min"]
    assert com_ap["economia_mensal"] == pytest.approx(sem_ap * 0.15 / 0.55, rel=1e-3)
    assert "C02" in com_ap["resumo"]["pt-BR"]


def test_simulacao_nunca_aumenta_custo():
    assert checks.simula_frequencia(100, 10, 48, 1.3) == 100
    assert checks.simula_frequencia(100, 288, 48, 1.3) < 100


def test_run_rules_degrada_para_sem_acesso(cfg, th):
    class Runner:
        def sql(self, statement, params=None, **kw):
            if "c03" in statement or "auto_termination_minutes" in statement:
                raise RuntimeError("[TABLE_OR_VIEW_NOT_FOUND] clusters")
            return []

    res = rules.run_rules(Runner(), ctx(cfg, th), rules.ALL_RULES)
    assert res["status"]["C03"]["status"] == "sem_acesso"
    assert res["status"]["C14"]["status"] == "ok"


def test_adaptador_gcp(cfg):
    a = adapters.para("gcp")
    assert a.classifica_sku("PREMIUM_ALL_PURPOSE_COMPUTE") == "all-purpose"
    assert a.classifica_sku("PREMIUM_JOBS_SERVERLESS_COMPUTE_US_EAST4") == "jobs"
    assert a.classifica_sku("PREMIUM_SQL_PRO_COMPUTE") == "sql"
    assert a.atributos_no("n2-highmem-8") == {"familia": "n2", "vcpus": 8, "memoria_gb": 64, "ssd_local": False}
    assert a.preco_vm("n2-standard-4", "us-central1") > 0
    assert a.usa_spot({"gcp_attributes": {"availability": "PREEMPTIBLE_WITH_FALLBACK_GCP"}})
    assert re.search(r"/jobs/42$", a.link_objeto("https://ws", "job", "42"))
    assert adapters.para("aws").preco_vm("m5.xlarge") is None  # sem tabela carregada: só DBU, com aviso


def test_c14_falhas_consecutivas_e_pausa_do_proprio_cliente(cfg, th):
    import copy
    th = copy.deepcopy(th)
    th["C14"]["falhas_consecutivas"] = 3
    c = ctx(cfg, th)
    rows = {"c14_jobs_falhando.sql": [
        _c14_row(job_id="s", pct_sucesso=80, sucessos=96, falhas_seguidas=4),
        _c14_row(job_id="p", paused=True, falhas_seguidas=3, dias_com_execucao=10),
        _c14_row(job_id="ok", pct_sucesso=80, sucessos=96, falhas_seguidas=1)]}
    out = {f["objeto_id"]: f for f in checks.C14().evaluate(c, rows)}
    assert out["s"]["acao"]["tipo"] == "pausar_job" and out["s"]["extra"]["regra"] == "seguidas"
    assert out["s"]["economia_mensal"] == pytest.approx(money(300 * 0.2, 30, cfg))
    assert out["p"]["severidade"] == "info" and out["p"]["extra"]["pausado_cliente"] and out["p"]["acao"] is None
    assert {e["k"]: e["v"] for e in out["p"]["evidencia"]}["custo_evitado_mensal"] == pytest.approx(money(300 / 10 * 30, 30, cfg))
    assert out["ok"]["acao"] is None, "uma falha seguida não aciona a regra"
    th["C14"]["falhas_consecutivas"] = 0
    assert {f["objeto_id"]: f for f in checks.C14().evaluate(ctx(cfg, th), rows)}["s"]["acao"] is None


def test_c04_memoria_cheia_ou_swap_nao_e_folga(cfg, th):
    base = {"workspace_id": "111", "cluster_name": "nrt", "worker_node_type": "n2-highmem-8", "cluster_source": "UI", "tags": {},
            "cpu_media": 10, "cpu_p95": 15, "mem_media": 60, "amostras": 500, "dias": 30, "custo_usd": 1000}
    rows = {"c04_cpu_baixa.sql": [{**base, "cluster_id": "memoria", "mem_p95": 80}, {**base, "cluster_id": "swap", "mem_p95": 50},
                                  {**base, "cluster_id": "folga", "mem_p95": 40}],
            "c04_memoria.sql": [{"workspace_id": "111", "cluster_id": "swap", "swap_media": 20.0},
                                {"workspace_id": "111", "cluster_id": "folga", "swap_media": 0.0}]}
    out = {f["objeto_id"]: f for f in rules.checks2.C04().evaluate(ctx(cfg, th), rows)}
    assert set(out) == {"folga"} and out["folga"]["confianca"] == "media"


def test_streaming_fora_do_c03_c04_c43(cfg):
    for nome in ("c03_auto_termination.sql", "c04_cpu_baixa.sql", "c43_spot.sql"):
        sql = render(nome, cfg)
        assert "streaming AS (" in sql and "LEFT ANTI JOIN streaming" in sql, nome


def test_vm_e_storage_sem_o_desconto_da_databricks(cfg, th):
    c = ctx({**cfg, "desconto": 0.32, "cambio": 1.0}, th)
    assert money(c.nuvem(100.0), 30, c.cfg) == pytest.approx(100.0), "fatura da nuvem não tem o desconto da Databricks"
    assert money(100.0, 30, c.cfg) == pytest.approx(68.0), "DBU continua com o desconto"


def test_rateio_do_all_purpose_normalizado():
    import os
    from rules.engine import SQL_DIR
    for nome in ("c06_frequencia.sql", "c07_tabelas.sql", "c19_sdp.sql", "c35_ingestao_streaming.sql", "c45_produtores.sql"):
        with open(os.path.join(SQL_DIR, nome)) as fh:
            sql = fh.read()
        assert "least(1," not in sql and "horas_tarefas_cluster" in sql, nome



def test_c02_tres_saidas(cfg, th):
    base = {"workspace_id": "111", "cluster_name": "c", "owned_by": "x", "jobs_distintos": 3, "execucoes_externas": 0, "dags_externos": 0,
            "horas_externas": 0, "exemplos_jobs": [], "exemplos_dags": [], "dias_observados": 30, "custo_cluster_usd": 7200}
    rows = {"c02_producao_all_purpose.sql": [
        {**base, "cluster_id": "nrt", "execucoes_jobs": 40, "horas_jobs": 3600, "horas_ligado": 720},     # sobrepostas: contínuo
        {**base, "cluster_id": "lote", "execucoes_jobs": 60, "horas_jobs": 120, "horas_ligado": 720},     # 2 h por execução
        {**base, "cluster_id": "curto", "execucoes_jobs": 3000, "horas_jobs": 150, "horas_ligado": 720}]}  # 3 min por execução
    c = ctx(cfg, th)
    out = {f["objeto_id"]: f for f in checks.C02().evaluate(c, rows)}
    razao = c.razao_jobs_ap()
    assert out["nrt"]["extra"]["caminho"] == "job_continuo" and out["nrt"]["confianca"] != "alta"
    assert out["nrt"]["economia_mensal"] == pytest.approx(money(7200 * (1 - razao), 30, cfg), rel=1e-3)
    assert out["lote"]["extra"]["caminho"] == "job_cluster" and 0 < out["lote"]["economia_mensal"] < money(7200 * 120 / 720, 30, cfg)
    assert out["curto"]["extra"]["caminho"] == "teto" and out["curto"]["economia_mensal"] == 0 and out["curto"]["extra"]["teto_mensal"] > 0


def test_c08_leitura_por_view_e_de_todos_os_workspaces(cfg):
    sql = render("c07_tabelas.sql", cfg)
    leituras = sql.split("lin_leituras AS (")[1].split("custo_direto AS")[0]
    assert "AND direct_access" not in leituras and ":workspaces" not in leituras, "view e outros workspaces contam como leitura"
    assert "job_run_id" in sql.split("escritas AS (")[1].split("lin_leituras AS")[0], "escritas por execução"


def test_c08_confianca_baixa_e_custo_do_produtor(cfg, th):
    rows = {"c07_tabelas.sql": [{"tabela": "c.s.t1", "workspace_id": "111", "produtor_tipo": "JOB", "produtor_id": "9", "produtor_nome": "j",
                                 "escritas_janela": 90, "escritas_periodo": 30, "dias_com_escrita": 90, "ultima_escrita": None,
                                 "leituras_janela": 0, "leituras_periodo": 0, "leitores_distintos": 0, "ativos_bi_e_genie": 0,
                                 "pipelines_consumidores": 0, "ultima_leitura": None, "custo_produtor_usd": 300,
                                 "custo_produtor_ap_usd": 0, "tabelas_do_produtor": 1}]}
    c = ctx(cfg, th)
    f = next(x for x in checks.C07().evaluate(c, rows) if x["check_id"] == "C08")
    assert f["confianca"] == "baixa" and f["custo_ref"] == "job:9"
    # Para desligar o produtor: link do job e a mesma chave do fluxo que o C45 grava para ele.
    from rules.engine import fid
    assert f["extra"]["link_produtor"] == "https://ws1/jobs/9" and f["extra"]["produtor_tipo"] == "job"
    assert f["extra"]["fluxo_c45"] == fid("C45", c.origem, "111", "job", "9")


def test_c15_preco_e_falhas_dos_dags(cfg, th):
    base = {"workspace_id": "111", "horas": 50, "custo_ap_usd": 0, "clusters": ["k1"]}
    rows = {"c15_submit_run.sql": [
        {**base, "dag_id": "111:quebrado", "dag": "quebrado", "execucoes": 120, "falhas": 120, "sucessos": 0, "custo_usd": 900, "custo_falhas_usd": 900},
        {**base, "dag_id": "111:instavel", "dag": "instavel", "execucoes": 100, "falhas": 60, "sucessos": 40, "custo_usd": 1000, "custo_falhas_usd": 600},
        {**base, "dag_id": "111:ok", "dag": "ok", "execucoes": 100, "falhas": 0, "sucessos": 100, "custo_usd": 500, "custo_falhas_usd": 0}]}
    out = {f["objeto_nome"]: f for f in rules.checks2.C15().evaluate(ctx(cfg, th), rows)}
    assert out["quebrado"]["economia_mensal"] == pytest.approx(money(900, 30, cfg)) and "100%" in out["quebrado"]["titulo"]["pt-BR"]
    assert out["instavel"]["economia_mensal"] == pytest.approx(money(300, 30, cfg))
    assert out["ok"]["economia_mensal"] == 0 and out["ok"]["custo_base_mensal"] == pytest.approx(money(500, 30, cfg))
    assert all(f["acao"] is None and f["objeto_tipo"] == "dag" for f in out.values())


def test_c16_inclui_vm_e_dag_sem_acao(cfg, th):
    c = ctx(cfg, th)
    base = {"workspace_id": "111", "tags": {}, "deployment_kind": None, "dbus": 1000, "custo_usd": 150, "execucoes": 30,
            "duracao_media_min": 40, "horas": 20, "worker_node_type": "n2-highmem-8", "horas_no": 200}
    rows = {"c16_photon.sql": [{**base, "job_id": "1", "tipo": "job", "name": "j"},
                               {**base, "job_id": "111:dag_x", "tipo": "dag", "name": "dag_x"}]}
    out = {f["objeto_id"]: f for f in checks.C16().evaluate(c, rows)}
    assert out["1"]["custo_base_mensal"] > money(150, 30, c.cfg), "a VM entra no custo atual"
    assert out["111:dag_x"]["objeto_tipo"] == "dag" and out["111:dag_x"]["acao"] is None


def test_cascata_c13_que_substitui_o_cluster_zera_as_seguintes():
    from rules.cascata import cascata
    base = {"status": "aberto", "confianca": "media", "custo_ref": "cluster:k1", "custo_base_mensal": 1000, "objeto_id": "k1"}
    fs = [{**base, "id": "a", "check_id": "C13", "economia_mensal": 300, "extra": {"modo": "substituir"}},
          {**base, "id": "b", "check_id": "C03", "economia_mensal": 200, "extra": {}},
          {**base, "id": "c", "check_id": "C04", "economia_mensal": 150, "extra": {}}]
    cas = cascata(fs)
    assert cas["por_achado"]["a"] == 300 and cas["por_achado"]["b"] == 0 and cas["por_achado"]["c"] == 0


def test_c39_interativo_com_agendados_fica_misto(th):
    from rules.checks4 import classificar
    perfil = {"frac_interativo": 0.7, "usuarios": 3, "execucoes": 1000, "execucoes_agendadas": 400}
    assert classificar(perfil, "ws-ingestao", th["C39"], {}) == ("misto", "gasto")
    assert classificar({**perfil, "execucoes_agendadas": 10}, "ws", th["C39"], {})[0] == "desenvolvimento"


def test_c42_base_com_zeros_e_mesmo_dia_da_semana(cfg):
    sql = render("c42_anomalia_gasto.sql", cfg)
    assert "coalesce(d.custo_usd, 0)" in sql and "dayofweek" in sql
