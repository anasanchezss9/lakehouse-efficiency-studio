"""Marco 2: checks C04-C24, cascata de economia e ajustes auditados do admin."""

import copy
import os

import pytest

import config
from rules import checks2
from rules.cascata import cascata
from rules.engine import money, render
from store import MemoryStore
from test_rules import ctx

NOVOS_SQL = ["c04_cpu_baixa.sql", "c05_warehouses.sql", "c06_frequencia.sql", "c09_dc_custo.sql", "c09_dc_nomes.sql", "c09_data_classification.sql",
             "c12_po_externas.sql", "c15_submit_run.sql", "c19_sdp.sql", "c21_pools.sql", "c24_storage.sql"]


@pytest.mark.parametrize("name", NOVOS_SQL)
def test_sql_novo_so_le_a_camada_de_fontes(cfg, name):
    sql = render(name, cfg)
    assert "system." not in sql
    assert f"`{cfg['catalogo_app']}`.`{cfg['schema_fontes']}`." in sql
    assert "{{" not in sql and "{%" not in sql


def test_sql_novo_renderiza_para_a_fonte_real(cfg):
    for name in NOVOS_SQL:
        sql = render(name, cfg, "real")
        assert f"`{cfg['schema_fontes_real']}`." in sql and f"`{cfg['schema_fontes']}`." not in sql


def test_c04_rightsizing_proporcional_a_cpu(cfg, th):
    rows = {"c04_cpu_baixa.sql": [{"workspace_id": "111", "cluster_id": "c1", "cluster_name": "etl", "worker_node_type": "n2-highmem-8",
                                   "cpu_media": 12, "cpu_p95": 24, "mem_media": 30, "amostras": 5000, "dias": 30, "custo_usd": 10000}]}
    f = checks2.C04().evaluate(ctx(cfg, th), rows)[0]
    ev = {e["k"]: e["v"] for e in f["evidencia"]}
    assert ev["reducao_estimada"] == 50 and f["custo_ref"] == "cluster:c1" and f["custo_base_mensal"] > f["economia_mensal"]


def test_c05_auto_stop_alto_gera_acao_e_classic_so_recomendacao(cfg, th):
    rows = {"c05_warehouses.sql": [
        {"workspace_id": "111", "warehouse_id": "w1", "warehouse_name": "bi", "warehouse_type": "SERVERLESS", "warehouse_size": "Small",
         "auto_stop_minutes": 60, "custo_usd": 3000, "tags": {"les_demo": "true"}},
        {"workspace_id": "111", "warehouse_id": "w2", "warehouse_name": "legado", "warehouse_type": "CLASSIC", "warehouse_size": "Large",
         "auto_stop_minutes": 10, "custo_usd": 3000, "tags": {}}]}
    rows["c05_ociosidade.sql"] = [{"workspace_id": "111", "warehouse_id": "w1", "minutos_poupados": 600, "minutos_ligado_est": 6000,
                                   "consultas": 900}]
    out = {f["objeto_id"]: f for f in checks2.C05().evaluate(ctx(cfg, th), rows)}
    assert out["w1"]["acao"]["tipo"] == "auto_stop_warehouse" and out["w1"]["acao"]["params"]["minutos"] == th["C05"]["auto_stop_max"]
    assert out["w1"]["extra"]["les_demo"] is True and out["w1"]["confianca"] == "media"
    assert out["w1"]["economia_mensal"] == pytest.approx(money(3000 * 0.1, 30, cfg)), "espera ociosa medida: 600 de 6000 min"
    assert out["w2"]["acao"] is None and out["w2"]["economia_mensal"] == 0, "classic para serverless só informa (DBU mais caro)"
    sem_medida = checks2.C05().evaluate(ctx(cfg, th), {"c05_warehouses.sql": [{**rows["c05_warehouses.sql"][0], "auto_stop_minutes": 0}]})[0]
    assert sem_medida["acao"] and sem_medida["economia_mensal"] == 0 and sem_medida["confianca"] == "baixa", "auto-stop 0 entra; sem medida, sem valor"


def test_c06_desconta_a_parte_all_purpose(cfg, th):
    base = {"workspace_id": "111", "job_id": "9", "name": "stream", "deployment_kind": None, "trigger_type": "CRON",
            "execucoes_dia": 288, "horas_dia": 12}
    so_direto = checks2.C06().evaluate(ctx(cfg, th), {"c06_frequencia.sql": [{**base, "custo_direto_usd": 3000, "custo_ap_usd": 0}]})[0]
    so_ap = checks2.C06().evaluate(ctx(cfg, th), {"c06_frequencia.sql": [{**base, "custo_direto_usd": 0, "custo_ap_usd": 3000}]})[0]
    assert so_ap["economia_mensal"] < so_direto["economia_mensal"], "a migração do C02 vem antes na cascata"
    assert so_ap["custo_ref"] == "job:9"


def _c09(**kw):
    r = {"workspace_id": "222", "catalog_id": "cat-1", "catalogo": "explora_sandbox", "custo_usd": 5000, "dias": 30, "criacoes": 900,
         "nomes_distintos": 800, "nomes_safra": 780, "exclusoes": 600, "schemas_safra": ["exploracao"], "catalogo_sandbox": True}
    r.update(kw)
    return r


def _ev09(c, *linhas):
    return checks2.C09().evaluate(c, {"c09_catalogos": list(linhas)})


def test_c09_por_catalogo_sandbox_safras_e_recriacao(cfg, th):
    c = ctx(cfg, th)
    sand = _ev09(c, _c09())[0]
    assert sand["severidade"] == "alta" and sand["economia_mensal"] == pytest.approx(money(5000, 30, cfg))
    assert sand["objeto_tipo"] == "catalogo" and sand["custo_ref"] == "dc:222:cat-1" and sand["confianca"] == "media"
    # Catálogo curado com metade dos nomes em safras: economia proporcional, confiança baixa.
    saf = _ev09(c, _c09(catalogo="mkt", catalogo_sandbox=False, nomes_distintos=100, nomes_safra=50, criacoes=150))[0]
    assert saf["economia_mensal"] == pytest.approx(money(2500, 30, cfg)) and saf["confianca"] == "baixa"
    # Recriação com os mesmos nomes: não estima economia e o texto não recomenda CREATE OR REPLACE como solução.
    rec = _ev09(c, _c09(catalogo="gold", catalogo_sandbox=False, nomes_distintos=4, nomes_safra=0, criacoes=240))[0]
    assert rec["economia_mensal"] == 0 and rec["extra"]["recriacao"] and rec["severidade"] == "media"
    assert "reaproveita" in rec["resumo"]["pt-BR"] and "troque DROP" not in rec["resumo"]["pt-BR"].lower()
    for f in (sand, saf, rec):
        assert "troque drop + create por create or replace" not in f["resumo"]["pt-BR"].lower()
    assert _ev09(c, _c09(custo_usd=50)) == []


def test_c09_sql_le_eventos_do_uc_em_nivel_de_conta(cfg):
    criacoes = render("c09_data_classification.sql", cfg)
    assert "coalesce(nullif(workspace_id, '0'), request_params['workspace_id'])" in criacoes
    assert "usage_metadata.catalog_id" in render("c09_dc_custo.sql", cfg) and "getCatalog" in render("c09_dc_nomes.sql", cfg)
    assert "getCatalog" not in criacoes and "response.result" not in criacoes, "as criações não leem a resposta JSON"


class _RunnerC09:
    """Passo 1 devolve custo em `n_ws` workspaces; o passo 2 dá os nomes; o passo 3 responde por lote ou falha."""

    def __init__(self, n_ws, falhar_lotes=(), falhar_nomes=False, custo=5000.0):
        self.n_ws, self.falhar, self.falhar_nomes, self.custo = n_ws, set(falhar_lotes), falhar_nomes, custo
        self.lotes: list[dict] = []
        self.nomes: list[dict] = []
        self.timeouts: list[int] = []

    def sql(self, statement, params=None, timeout_s=240):
        from core import DatabricksError
        self.timeouts.append(timeout_s)
        if "dias_desde_inicio" in statement:
            return [{"workspace_id": str(1000 + i), "catalog_id": f"cat-{i}", "custo_usd": self.custo - i, "dias": 30,
                     "dias_desde_inicio": 12} for i in range(self.n_ws)] + [
                    {"workspace_id": "9999", "catalog_id": "x", "custo_usd": 10, "dias": 30, "dias_desde_inicio": 3}]
        if "getCatalog" in statement:
            self.nomes.append(params)
            if self.falhar_nomes:
                raise DatabricksError(504, "Consulta excedeu o tempo limite (180 s).")
            return [{"catalog_id": i, "catalogo": f"cat_{i.split('-')[1]}" + ("_sandbox" if i == "cat-0" else "")}
                    for i in params["catalog_ids"].split(",")]
        if "unityCatalog" not in statement:
            return []                       # preços e demais consultas do motor
        self.lotes.append(params)
        if len(self.lotes) in self.falhar:
            raise DatabricksError(504, "Consulta excedeu o tempo limite (180 s).")
        cats = set(params["catalogos"].split(","))
        out = []
        for w in params["workspaces"].split(","):
            i = int(w) - 1000
            cat = f"cat_{i}_sandbox" if f"cat_{i}_sandbox" in cats else f"cat_{i}"
            out.append({"workspace_id": w, "catalogo": cat, "criacoes": 10, "nomes_distintos": 10, "nomes_safra": 0,
                        "exclusoes": 0, "schemas_safra": []})
        return out


def _th_lote(th, n):
    return {**th, "C09": {**th["C09"], "lote_workspaces": n}}


def test_c09_le_o_audit_so_onde_ha_custo_com_janelas_curtas(cfg, th):
    r = _RunnerC09(60)
    c = ctx({**cfg, "padroes": {**cfg["padroes"], "regex_sandbox": "(?i)sandbox"}}, _th_lote(th, 25))
    fs, rows = checks2.C09().run(r, c)
    assert len(r.nomes) == 1 and len(r.nomes[0]["catalog_ids"].split(",")) == 60 and "x" not in r.nomes[0]["catalog_ids"]
    assert r.nomes[0]["dias_nomes"] == th["C09"]["dias_nomes_catalogo"]
    assert [len(p["workspaces"].split(",")) for p in r.lotes] == [25, 25, 10]
    assert "9999" not in ",".join(p["workspaces"] for p in r.lotes), "abaixo do custo mínimo não lê o audit"
    assert r.lotes[0]["dias_criacoes"] == th["C09"]["dias_criacoes"] and r.lotes[0]["workspaces"].split(",")[0] == "1000"
    assert max(r.timeouts) <= th["C09"]["timeout_lote_s"]
    assert len(fs) == 60 and not any(f["extra"]["parcial"] for f in fs) and "_faltando" not in rows
    sand = next(f for f in fs if f["extra"]["catalog_id"] == "cat-0")
    assert sand["extra"]["sandbox"] and sand["severidade"] == "alta", "o padrão de sandbox casa no Python"
    padrao = checks2.C09().run(_RunnerC09(60), ctx(cfg, th))
    assert len(padrao[1]["c09_data_classification.sql"]) == 60


def test_c09_sem_custo_nao_le_o_audit(cfg, th):
    r = _RunnerC09(0)
    fs, _ = checks2.C09().run(r, ctx(cfg, th))
    assert fs == [] and r.lotes == [] and r.nomes == []


def test_c09_lote_com_tempo_limite_vira_achado_parcial_sem_derrubar_a_analise(cfg, th):
    import rules
    r = _RunnerC09(60, falhar_lotes={2})
    fs, rows = checks2.C09().run(r, ctx(cfg, _th_lote(th, 25)))
    parciais = [f for f in fs if f["extra"]["parcial"]]
    assert len(fs) == 60 and len(parciais) == 25
    f = parciais[0]
    assert f["confianca"] == "baixa" and f["economia_mensal"] == 0 and f["custo_base_mensal"] > 0
    assert "Análise parcial" in f["resumo"]["pt-BR"] and "Partial analysis" in f["resumo"]["en"]
    assert {e["k"] for e in f["evidencia"]} >= {"analise_parcial", "criacoes", "nomes_safra"}, "o guia usa as mesmas evidências"
    assert rows["_faltando"][0]["sql"].startswith("c09_data_classification.sql (lote 2/3")
    res = rules.run_rules(_RunnerC09(60, falhar_lotes={1}), ctx(cfg, th), [checks2.C09()])
    st = res["status"]["C09"]
    assert st["status"] == "ok" and len(st["parcial"]) == 1 and "tempo limite" in st["erro"]
    assert len(res["findings"]) == 60


def test_c09_sem_nomes_dos_catalogos_sai_parcial(cfg, th):
    r = _RunnerC09(10, falhar_nomes=True)
    fs, rows = checks2.C09().run(r, ctx(cfg, th))
    assert len(fs) == 10 and all(f["extra"]["parcial"] for f in fs) and r.lotes == []
    assert rows["_faltando"][0]["sql"] == "c09_dc_nomes.sql" and fs[0]["objeto_nome"].startswith("cat-")


def test_c09_orcamento_esgotado_pula_os_lotes_restantes(cfg, th, monkeypatch):
    relogio = iter([0.0, 0.0, 500.0, 500.0, 500.0])
    monkeypatch.setattr(checks2, "_agora", lambda: next(relogio, 500.0))
    r = _RunnerC09(60)
    fs, rows = checks2.C09().run(r, ctx(cfg, _th_lote(th, 25)))
    assert len(r.lotes) == 1 and len(fs) == 60
    assert sum(f["extra"]["parcial"] for f in fs) == 35
    assert all("orçamento" in x["erro"] for x in rows["_faltando"]) and len(rows["_faltando"]) == 2


def test_c09_sql_recorta_o_audit(cfg):
    passo1 = render("c09_dc_custo.sql", cfg)
    assert "`audit`" not in passo1 and "DATA_CLASSIFICATION" in passo1 and "dias_desde_inicio" in passo1
    nomes, criacoes = render("c09_dc_nomes.sql", cfg), render("c09_data_classification.sql", cfg)
    assert ":dias_nomes" in nomes and "split(:catalog_ids" in nomes
    assert ":dias_criacoes" in criacoes and "split(:catalogos" in criacoes and "split(:workspaces" in criacoes
    for sql in (nomes, criacoes):
        assert "date_sub(current_date(), :dias)" not in sql, "o audit não varre o período inteiro"


def test_padrao_vazio_nao_casa_com_tudo(cfg, th):
    from rules.engine import rx
    assert rx("") == "^$" and rx(None) == "^$" and rx("(?i)sandbox") == "(?i)sandbox"
    p = checks2.C09().params(ctx({**cfg, "padroes": {**cfg["padroes"], "regex_sandbox": ""}}, th))
    assert p["regex_sandbox"] == "^$"


def test_c12_po_e_externas(cfg, th):
    rows = {"c12_po_externas.sql": [
        {"tipo": "managed_sem_po", "catalog_name": "cat", "schema_name": "vendas", "tabelas": 12, "gb": 300, "ultima_alteracao": None},
        {"tipo": "externas", "catalog_name": "cat", "schema_name": "raw", "tabelas": 5, "gb": None, "ultima_alteracao": None}]}
    out = checks2.C12().evaluate(ctx(cfg, th), rows)
    assert out[0]["acao"] == {"tipo": "predictive_optimization", "params": {"schema": "cat.vendas"}}
    assert out[1]["acao"] is None and out[1]["objeto_id"] == "cat.raw#externas"


def test_c15_c19_c21_c24(cfg, th):
    c = ctx(cfg, th)
    f15 = checks2.C15().evaluate(c, {"c15_submit_run.sql": [{"workspace_id": "111", "dag": "carga_vendas", "execucoes": 40, "horas": 20,
                                                              "falhas": 2, "clusters": ["ap-1"]}]})
    assert f15 and f15[0]["travas"][0]["k"] == "submit_run"
    f19 = checks2.C19().evaluate(c, {"c19_sdp.sql": [
        {"workspace_id": "111", "job_id": "1", "name": "medalhao", "trigger_type": "CRON", "usa_all_purpose": 1, "horas_30d": 700,
         "falhas": 3, "tarefas": 4, "com_dependencia": 3},
        {"workspace_id": "111", "job_id": "2", "name": "simples", "trigger_type": "CRON", "usa_all_purpose": 0, "horas_30d": 5,
         "falhas": 0, "tarefas": 1, "com_dependencia": 0}]})
    assert [f["objeto_id"] for f in f19] == ["1"] and f19[0]["economia_mensal"] == 0, "C19 é só detecção, sem economia"
    f21 = checks2.C21().evaluate(c, {"c21_pools.sql": [{"workspace_id": "111", "instance_pool_id": "p1", "instance_pool_name": "pool",
                                                        "node_type": "n2-standard-4", "min_idle_instances": 2, "horas_no_em_uso": 100}]})
    assert f21 and f21[0]["evidencia"][1]["v"] == 2 * 24 * 30  # o pool repõe o mínimo: as horas em uso não descontam
    f24 = checks2.C24().evaluate(c, {"c24_storage.sql": [{"catalog_name": "cat", "schema_name": "s", "table_name": "t", "table_owner": "x",
                                                          "gb_ativos": 100, "gb_time_travel": 250, "gb_vacuumable": 150,
                                                          "razao_inflado": 4, "active_files": 90000}]})
    assert f24 and f24[0]["economia_mensal"] > 0


def _f(i, check, econ, ref, base=None, status="aberto"):
    return {"id": i, "check_id": check, "economia_mensal": econ, "custo_ref": ref, "custo_base_mensal": base, "status": status,
            "categoria": "custo"}


def test_cascata_nao_soma_duas_vezes_o_mesmo_custo():
    fs = [_f("a", "C02", 600, "cluster:1", 1000), _f("b", "C03", 500, "cluster:1", 1000), _f("c", "C04", 400, "cluster:1", 1000)]
    c = cascata(fs)
    assert c["bruto"] == 1500 and c["liquido"] <= 1000
    # C02 primeiro (600); C03 atua sobre os 400 que sobram (50% deles); C04 sobre o resto.
    assert c["por_achado"]["a"] == 600 and c["por_achado"]["b"] == 200 and c["por_achado"]["c"] == 80
    assert [p["check_id"] for p in c["passos"]] == ["C02", "C03", "C04"]


def test_cascata_mesma_alavanca_fica_com_a_maior_e_ignora_resolvidos():
    fs = [_f("a", "C06", 300, "job:9", 1000), _f("b", "C07", 200, "job:9", 1000), _f("c", "C22", 250, "job:9", 1000),
          _f("d", "C03", 999, "cluster:2", 2000, status="resolvido"), _f("e", "C10", 0, "job:9")]
    c = cascata(fs)
    assert c["liquido"] == 300 and c["por_achado"].get("b", 0) == 0 and "d" not in c["por_achado"]


def test_cascata_objetos_diferentes_somam():
    c = cascata([_f("a", "C03", 100, "cluster:1", 500), _f("b", "C03", 200, "cluster:2", 500)])
    assert c["liquido"] == 300 and c["sobreposicao"] == 0


def test_admin_ajuste_validado_auditado_e_aplicado(cfg, th):
    th = copy.deepcopy(th)
    assert config.validar(cfg, th, "modo_automatico.por_acao.pausar_job", "desligado") == "desligado"
    assert config.validar(cfg, th, "limiares.C05.auto_stop_max", "15") == 15
    for chave, valor in [("modo", "producao"), ("executor.client_id", "x"), ("modo_automatico.global", "talvez"),
                         ("aprovacao.duas_pessoas_riscos", ["medio"]), ("aprovacao.aprovacao_obrigatoria_riscos", ["alto"]), ("desconto", 2), ("limiares.C05.auto_stop_max", -1)]:
        with pytest.raises(ValueError):
            config.validar(cfg, th, chave, valor)
    st = MemoryStore()
    st.save_config("limiares.C05.auto_stop_max", 15, 10, {"email": "admin@x"}, "teste")
    st.save_config("limiares.C05.auto_stop_max", 20, 15, {"email": "admin@x"}, "teste 2")
    assert st.config_atual() == {"limiares.C05.auto_stop_max": 20}
    assert [r["versao"] for r in st.list_config()] in ([2, 1], [1, 2])
    config.aplicar_ajuste(cfg, th, "limiares.C05.auto_stop_max", 20)
    config.aplicar_ajuste(cfg, th, "modo_automatico.por_acao.pausar_job", "desligado")
    assert th["C05"]["auto_stop_max"] == 20 and not config.auto_enabled(cfg, "pausar_job")


def test_tracing_desligado_sem_pacote_ou_experimento():
    import tracing
    if not os.getenv("LES_MLFLOW_EXPERIMENT_ID"):
        assert tracing.ESTADO["ativo"] is False
    f = tracing.trace("x")(lambda a: a + 1)
    assert f(1) == 2


def test_razao_jobs_ap_usa_o_tier_da_conta(cfg, th):
    c = ctx(cfg, th)
    c.precos = {"PREMIUM_ALL_PURPOSE_COMPUTE": 0.55, "PREMIUM_JOBS_COMPUTE": 0.15, "ENTERPRISE_ALL_PURPOSE_COMPUTE": 0.65,
                "ENTERPRISE_JOBS_COMPUTE": 0.20, "ENTERPRISE_JOBS_COMPUTE_(PHOTON)": 0.20}
    assert round(c.razao_jobs_ap(), 3) == round(0.15 / 0.55, 3)
    c.tier = "ENTERPRISE"
    assert round(c.razao_jobs_ap(), 3) == round(0.20 / 0.65, 3)


def test_duracao_usa_execucao_das_tarefas_sem_a_partida():
    import live
    run = {"run_duration": 665238, "execution_duration": 0, "tasks": [{"execution_duration": 133000, "setup_duration": 531000}]}
    assert round(live._dur_min(run), 2) == round(133000 / 60000, 2)
    assert round(live._dur_min({"run_duration": 60000}), 2) == 1.0


def test_c03_sem_horas_nao_mostra_zero_como_medido(cfg, th):
    from rules import checks
    r = {"workspace_id": "111", "cluster_id": "c9", "cluster_name": "novo", "auto_termination_minutes": 0, "horas_ligado": 0,
         "horas_ociosas": 0, "custo_usd": 0, "tags": {}, "owned_by": "x", "dias_observados": 0, "worker_node_type": "n2"}
    f = checks.C03().evaluate(ctx(cfg, th), {"c03_auto_termination.sql": [r]})[0]
    ev = {e["k"]: e["v"] for e in f["evidencia"]}
    assert ev["custo_mensal"]["pt-BR"] == "sem dados ainda" and f["economia_mensal"] == 0
    assert "atraso" in f["resumo"]["pt-BR"] and "0 h" not in f["resumo"]["pt-BR"]
