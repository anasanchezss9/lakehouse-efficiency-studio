"""C61 (jobs curtos em all-purpose, a partida pesa), a regra de decisão de rede interna de 01/12 no
C02, C34 e C61, a conciliação C02 × C61 e a cascata sem dupla contagem."""

import pytest

import guides
from rules import checks, checks3, checks6
from rules.cascata import cascata
from rules.engine import money, render
from rules.matriz import matriz
from test_rules import ctx

SQL = "c61_jobs_curtos_all_purpose.sql"


def _c61(**kw):
    r = {"workspace_id": "111", "cluster_id": "k-ap", "cluster_name": "ap-ops", "owned_by": "x", "policy_id": None, "area": "plataforma",
         "worker_node_type": "n2-standard-4", "workers": 1, "auto_termination_minutes": 120, "run_type": "JOB_RUN",
         "job_chave": "77", "job_id": "77", "nome": "chk_estoque_5min", "job_tags": {}, "execucoes": 8640, "dias_com_execucao": 30,
         "duracao_p50_min": 2.0, "horas_tarefa": 288.0, "horas_tarefa_cluster": 600.0, "horas_ligado": 720.0, "dias_observados": 30,
         "custo_cluster_usd": 1200.0, "leituras_uc": 0, "leituras_path": 0, "rede_configuracao": False,
         "partida_amostras": 0, "partida_p50_min": None, "partida_p90_min": None}
    r.update(kw)
    return r


def _ev(f):
    return {e["k"]: e["v"] for e in f["evidencia"]}


def test_sql_c61_so_le_a_camada_de_fontes(cfg):
    for origem, schema in (("sintetico", cfg["schema_fontes"]), ("real", cfg["schema_fontes_real"])):
        sql = render(SQL, cfg, origem)
        assert "system." not in sql and "{{" not in sql and f"`{cfg['catalogo_app']}`.`{schema}`." in sql
        assert ":workspaces" in sql and ":dias" in sql and ":execucoes_dia_min" in sql
        assert "'JOB_RUN', 'SUBMIT_RUN'" in sql and "cluster_source IN ('UI', 'API')" in sql
        assert "source_path IS NOT NULL" in sql, "rede interna pela linhagem (path fora do Unity Catalog)"


def test_c61_serverless_sem_rede_compara_os_quatro_caminhos(cfg, th):
    c = ctx(cfg, th)
    f = checks6.C61().evaluate(c, {SQL: [_c61()]})[0]
    x, ev = f["extra"], _ev(f)
    assert x["caminho"] == "serverless" and x["motivo"] == "sem_rede" and x["partida_fonte"] == "parametro"
    assert ev["partida_min"] == th["C61"]["partida_job_cluster_min"]
    assert set(x["caminhos"]) == {"serverless", "pool", "job_compute", "all_purpose"}
    cm = x["caminhos"]
    assert cm["serverless"]["custo_mensal"] < cm["all_purpose"]["custo_mensal"] < cm["job_compute"]["custo_mensal"]
    assert cm["job_compute"]["espera_min"] == ev["partida_min"] and cm["serverless"]["espera_min"] == 0
    assert f["economia_mensal"] == pytest.approx(cm["all_purpose"]["custo_mensal"] - cm["serverless"]["custo_mensal"], abs=0.05)
    assert "serverless porque não acessa a rede interna" in f["resumo"]["pt-BR"]
    assert "(a) job compute com pool" in f["resumo"]["pt-BR"] and "(d) all-purpose" in f["resumo"]["pt-BR"]
    assert any(t["k"] == "sem_pool_mais_caro" for t in f["travas"])
    assert f["custo_ref"] == "cluster:k-ap" and f["recomendacao"] == "partida_jobs_curtos" and f["acao"] is None


def test_c61_job_longo_fica_fora(cfg, th):
    assert checks6.C61().evaluate(ctx(cfg, th), {SQL: [_c61(duracao_p50_min=8.0)]}) == []


def test_c61_partida_medida_quando_ha_amostras(cfg, th):
    c = ctx(cfg, th)
    f = checks6.C61().evaluate(c, {SQL: [_c61(partida_amostras=51, partida_p50_min=3.3)]})[0]
    assert f["extra"]["partida_fonte"] == "medida" and _ev(f)["partida_min"] == 3.3
    pouco = checks6.C61().evaluate(c, {SQL: [_c61(partida_amostras=5, partida_p50_min=3.3)]})[0]
    assert pouco["extra"]["partida_fonte"] == "parametro"
    negativa = checks6.C61().evaluate(c, {SQL: [_c61(partida_amostras=99, partida_p50_min=-4)]})[0]
    assert negativa["extra"]["partida_fonte"] == "parametro", "partida medida não positiva não vale"
    assert checks6.C61().evaluate(c, {SQL: [_c61(partida_amostras=51, partida_p50_min=1.5)]}) == [], "job de 2 min com partida de 1,5 min"


def test_c61_rede_interna_sem_ncc_vai_para_pool_ou_all_purpose(cfg, th):
    c = ctx(cfg, th)
    f = checks6.C61().evaluate(c, {SQL: [_c61(rede_configuracao=True)]})[0]
    x = f["extra"]
    assert x["motivo"] == "rede_sem_ncc" and x["caminho"] in ("pool", "all_purpose")
    cm = x["caminhos"]
    assert x["caminho"] == ("pool" if cm["pool"]["custo_mensal"] < cm["all_purpose"]["custo_mensal"] else "all_purpose")
    assert "precisa da rede interna e o serverless não tem NCC" in f["resumo"]["pt-BR"]
    lin = checks6.C61().evaluate(c, {SQL: [_c61(leituras_path=12)]})[0]
    assert lin["extra"]["rede"]["sinal"] == "linhagem_path" and lin["extra"]["motivo"] == "rede_sem_ncc"
    ncc = ctx({**cfg, "padroes": {**cfg["padroes"], "ncc_serverless": True}}, th)
    g = checks6.C61().evaluate(ncc, {SQL: [_c61(rede_configuracao=True)]})[0]
    assert g["extra"]["caminho"] == "serverless" and g["extra"]["motivo"] == "ncc"


def test_rede_interna_sinais_e_confianca(cfg):
    r = checks.rede_interna
    assert r(cfg, configuracao=True)["confianca"] == "alta"
    assert r(cfg, configuracao=False, leituras_path=3)["sinal"] == "linhagem_path"
    uc = r(cfg, configuracao=False, leituras_uc=10)
    assert uc["sinal"] == "linhagem_uc" and not uc["precisa"] and uc["confianca"] == "media"
    nada = r(cfg, configuracao=False)
    assert nada["sinal"] == "sem_sinal" and not nada["precisa"] and nada["confianca"] == "baixa"


def _c02(**kw):
    r = {"workspace_id": "111", "cluster_id": "k-ap", "cluster_name": "ap-ops", "owned_by": "x", "policy_id": None, "area": None,
         "jobs_distintos": 3, "execucoes_jobs": 9000, "execucoes_externas": 0, "dags_externos": 0, "horas_jobs": 400,
         "horas_externas": 0, "exemplos_jobs": ["77"], "exemplos_dags": [], "horas_ligado": 720, "dias_observados": 30,
         "custo_cluster_usd": 1200, "rede_configuracao": False}
    r.update(kw)
    return r


def test_c02_destino_pela_rede_interna(cfg, th):
    c = ctx(cfg, th)
    f = checks.C02().evaluate(c, {"c02_producao_all_purpose.sql": [_c02()]})[0]
    assert f["extra"]["destino"] == "serverless" and "Destino sugerido: serverless" in f["resumo"]["pt-BR"]
    g = checks.C02().evaluate(c, {"c02_producao_all_purpose.sql": [_c02(rede_configuracao=True)]})[0]
    assert g["extra"]["destino"] == "job_compute" and "Destino: job compute classic" in g["resumo"]["pt-BR"]
    assert ":regex_rede_privada" in render("c02_producao_all_purpose.sql", cfg)


def test_c34_ncc_libera_e_pool_enquanto_bloqueado(cfg, th):
    from test_ata import _c34
    c = ctx(cfg, th)
    bloq = checks3.C34().evaluate(c, {"c34_serverless_jobs.sql": [_c34(precisa_rede_privada=True)]})[0]
    assert bloq["extra"]["destino"] == "pool" and [t["k"] for t in bloq["travas"]][:2] == ["rede_privada", "pool"]
    ncc = ctx({**cfg, "padroes": {**cfg["padroes"], "ncc_serverless": True}}, th)
    livre = checks3.C34().evaluate(ncc, {"c34_serverless_jobs.sql": [_c34(precisa_rede_privada=True)]})[0]
    assert livre["economia_mensal"] > 0 and livre["extra"]["destino"] == "serverless"


def test_conciliacao_c02_c61_e_cascata_sem_dupla_contagem(cfg, th):
    c = ctx(cfg, th)
    c02 = checks.C02().evaluate(c, {"c02_producao_all_purpose.sql": [_c02()]})
    c61 = checks6.C61().evaluate(c, {SQL: [_c61(), _c61(job_chave="78", job_id="78", nome="vitrine_10min", horas_tarefa=72.0,
                                                     execucoes=4320, duracao_p50_min=1.0)]})
    econ02 = c02[0]["economia_mensal"]
    fs = c02 + c61
    assert checks6.conciliar_c61(fs) == 1
    assert checks6.conciliar_c61(fs) == 0, "idempotente"
    frac = (288 + 72) / 400
    assert c02[0]["economia_mensal"] == pytest.approx(econ02 * (1 - frac), abs=0.05)
    assert c02[0]["extra"]["c61"]["fracao_horas"] == pytest.approx(frac, abs=1e-3)
    assert any(t["k"] == "c61" for t in c02[0]["travas"]) and "C61" in c02[0]["resumo"]["pt-BR"]
    baixa = cascata(fs)
    assert all(baixa["por_achado"][f["id"]] == 0 for f in c61 if f["confianca"] == "baixa"), "confiança baixa fica fora do KPI"
    assert baixa["fora_confianca_baixa"] == pytest.approx(sum(f["economia_mensal"] for f in c61 if f["confianca"] == "baixa"), abs=0.05)
    for f in c61:
        f["confianca"] = "media"
    cas = cascata(fs)
    assert all(cas["por_achado"][f["id"]] == pytest.approx(f["economia_mensal"]) for f in c61), "um achado por job: os dois contam"
    assert cas["liquido"] <= cas["bruto"] + 0.01
    m = matriz(fs, cas["por_achado"])
    assert sum(p["economia"] for p in m["pontos"]) == pytest.approx(cas["liquido"], abs=0.05)


def test_conciliacao_tira_todo_o_c02_quando_so_ha_jobs_curtos(cfg, th):
    c = ctx(cfg, th)
    c02 = checks.C02().evaluate(c, {"c02_producao_all_purpose.sql": [_c02(horas_jobs=288)]})
    c61 = checks6.C61().evaluate(c, {SQL: [_c61()]})
    checks6.conciliar_c61(c02 + c61)
    assert c02[0]["economia_mensal"] == 0
    cas = cascata(c02 + c61)
    assert c02[0]["id"] not in cas["por_achado"] or cas["por_achado"][c02[0]["id"]] == 0


@pytest.mark.parametrize("lang", ["pt-BR", "en"])
def test_guia_mostra_os_quatro_caminhos(cfg, th, lang):
    f = checks6.C61().evaluate(ctx(cfg, th), {SQL: [_c61(rede_configuracao=True)]})[0]
    md = guides.render(f, lang, cfg)["markdown"]
    for k in ("(a)", "(b)", "(c)", "(d)", "instance_pool_id"):
        assert k in md
    assert ("NCC" in md) and (f["extra"]["motivo_txt"][lang] in md)


def test_c61_valor_mensal(cfg, th):
    c = ctx(cfg, th)
    f = checks6.C61().evaluate(c, {SQL: [_c61()]})[0]
    vm, _ = c.vm_usd("k-ap", "n2-standard-4", 720, 2)
    assert _ev(f)["custo_atribuido_mensal"] == pytest.approx(money((1200 + vm) * 288 / 720, 30, cfg), abs=0.05)
