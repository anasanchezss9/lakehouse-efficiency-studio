"""C45 tempestividade consumida: SQL sobre a camada de fontes, grafo da linhagem, propagação da necessidade
dos consumidores, sugestão de cadência, economia, cascata e conciliação com C06/C07/C22, ação "Ajustar
agendamento" com as travas e os endpoints da aba."""

import copy

import pytest

import actions
import adapters
from conftest import HUB
from rules import checks5
from rules.cascata import cascata
from rules.checks import simula_frequencia
from rules.engine import Ctx, money, render
from store import MemoryStore
from test_actions import PESSOA, FakeExecutor, FakeWorkspace

WS = {"102": {"workspace_name": "transformacao", "workspace_url": HUB}}


def ctx(cfg, th):
    c = Ctx(cfg, th, adapters.para("gcp"), WS, 30, "sintetico")
    c.precos = {"PREMIUM_ALL_PURPOSE_COMPUTE": 0.55, "PREMIUM_JOBS_COMPUTE": 0.15}
    return c


def esc(job, tabela, sessoes=8640, p50=5, ws="102", tipo="JOB"):
    return {"evento": "escrita", "ent_tipo": tipo, "ent_id": job, "tabela": tabela, "workspace_id": ws, "sessoes": sessoes,
            "dias": 30, "p50_min": p50, "p90_min": p50}


def lei(tipo, ent, tabela, sessoes, p50, p90=None, ws="102", dias=30, horas=None):
    return {"evento": "leitura", "ent_tipo": tipo, "ent_id": ent, "tabela": tabela, "workspace_id": ws, "sessoes": sessoes, "dias": dias,
            "p50_min": p50, "p90_min": p90 or p50, "ultimas": ["2026-11-26T11:00:00Z", "2026-11-26T12:00:00Z"],
            "horas": horas or {}, "usuarios": 1, "exemplos_usuarios": ["analista@aurora.example"]}


def prod(job, nome, custo=300.0, execucoes=8640, p50=5, trigger="CRON", continuo=False, tipo="job", horas=None, **kw):
    return {"tipo": tipo, "objeto_id": job, "workspace_id": "102", "nome": nome, "trigger_type": trigger, "paused": False,
            "deployment_kind": None, "tags": {"area": "vendas"}, "continuo": continuo, "execucoes": execucoes, "dias_exec": 30,
            "intervalo_p50_min": p50, "horas": horas if horas is not None else execucoes * 2 / 60, "custo_direto_usd": custo,
            "custo_ap_usd": 0.0, **kw}


# raw -> silver -> três golds (o preset sintético): dashboard de hora em hora, Genie 1x/dia e query a cada 5 min.
def fluxo_preset():
    lin = [esc("31", "c.raw.ev"), lei("JOB", "32", "c.raw.ev", 8640, 5), esc("32", "c.silver.ev"),
           lei("JOB", "33", "c.silver.ev", 8640, 5), lei("JOB", "34", "c.silver.ev", 8640, 5), lei("JOB", "35", "c.silver.ev", 8640, 5),
           esc("33", "c.gold.vendas"), esc("34", "c.gold.resumo"), esc("35", "c.gold.ruptura"),
           lei("DASHBOARD", "painel-vendas", "c.gold.vendas", 360, 60, 60, horas={8: 30, 9: 30, 19: 30}),
           lei("GENIE", "genie-diretoria", "c.gold.resumo", 30, 1440),
           lei("QUERY", "monitor-ruptura", "c.gold.ruptura", 8640, 5, 6)]
    prods = [prod("31", "raw_5min"), prod("32", "silver_5min"), prod("33", "gold_vendas_5min"), prod("34", "gold_resumo_5min"),
             prod("35", "gold_ruptura_5min")]
    return {"c45_linhagem.sql": lin, "c45_produtores.sql": prods, "c45_consultas.sql": []}


def avaliar(cfg, th, rows):
    c = ctx(cfg, th)
    fs = checks5.C45().evaluate(c, rows)
    fl = {x["produtor_nome"]: x for x in c.saidas["C45"]["fluxos"]}
    return c, {f["objeto_nome"]: f for f in fs}, fl


@pytest.mark.parametrize("name", ["c45_linhagem.sql", "c45_produtores.sql", "c45_consultas.sql"])
def test_sql_so_le_a_camada_de_fontes(cfg, name):
    for origem, schema in (("sintetico", cfg["schema_fontes"]), ("real", cfg["schema_fontes_real"])):
        sql = render(name, cfg, origem)
        assert "system." not in sql and "{{" not in sql and f"`{cfg['catalogo_app']}`.`{schema}`.`table_lineage`" in sql
        assert ":workspaces" in sql and ":dias" in sql
    lin = render("c45_linhagem.sql", cfg)
    assert ":sessao_min" in lin and ":fuso" in lin and ":max_arestas" in lin and "LEFT SEMI JOIN tabelas" in lin


def test_params(cfg, th):
    p = checks5.C45().params(ctx(cfg, th))
    assert p["sessao_min"] == 3 and p["fuso"] == "America/Sao_Paulo" and p["max_arestas"] == 20000


def test_propagacao_binding_e_sugestao_no_fluxo_do_preset(cfg, th):
    c, fs, fl = avaliar(cfg, th, fluxo_preset())
    assert fl["gold_vendas_5min"]["status"] == "oportunidade" and fl["gold_vendas_5min"]["sugestao_min"] == 60
    assert fl["gold_vendas_5min"]["binding"]["nome"] == "painel-vendas"
    assert fl["gold_resumo_5min"]["sugestao_min"] == 1440 and fl["gold_resumo_5min"]["binding"]["subtipo"] == "GENIE"
    for nome in ("raw_5min", "silver_5min", "gold_ruptura_5min"):
        assert fl[nome]["status"] == "limitado" and fl[nome]["necessaria_min"] == 5, nome
        assert fl[nome]["binding"]["nome"] == "monitor-ruptura", "o consumidor mais exigente em TODOS os caminhos limita"
    assert fl["raw_5min"]["caminho"] == ["job:31", "tabela:c.raw.ev", "job:32", "tabela:c.silver.ev", "job:35",
                                         "tabela:c.gold.ruptura", "query:monitor-ruptura"]
    assert "Não dá para espaçar" in fl["raw_5min"]["explicacao"]["pt-BR"] and "monitor-ruptura" in fl["raw_5min"]["explicacao"]["en"]
    assert set(fs) == {"gold_vendas_5min", "gold_resumo_5min"}, "limitado não vira achado"
    f = fs["gold_vendas_5min"]
    assert f["confianca"] == "alta" and f["custo_ref"] == "job:33" and f["recomendacao"] == "ajustar_cadencia"
    assert f["acao"] == {"tipo": "ajustar_agendamento", "params": {"atual_min": 5.0, "novo_min": 60.0, "necessaria_min": 60.0,
                                                                  "hora_primeira_leitura": 8, "fuso_hora": "America/Sao_Paulo"}}
    # Nós do fluxo inteiro (inclusive os outros ramos) com status próprio; o diagrama mostra o ramo limitado também.
    t45 = c.saidas["C45"]
    ids = set(fl["gold_vendas_5min"]["ids"])
    assert {"query:monitor-ruptura", "genie:genie-diretoria", "job:31"} <= ids
    assert t45["nos"]["tabela:c.gold.vendas"]["status"] == "oportunidade" and t45["nos"]["tabela:c.gold.vendas"]["camada"] == "gold"
    assert t45["nos"]["tabela:c.silver.ev"]["status"] == "limitado" and t45["nos"]["tabela:c.raw.ev"]["camada"] == "raw"
    assert t45["nos"]["dashboard:painel-vendas"]["horas"] == {8: 30, 9: 30, 19: 30}
    assert ["job:33", "tabela:c.gold.vendas"] in t45["arestas"]


def test_economia_igual_ao_c06(cfg, th):
    _, fs, fl = avaliar(cfg, th, fluxo_preset())
    fator = th["C07"]["fator_partida"]
    esperado = 300 - simula_frequencia(300 / 30, 8640 / 30, 24, fator) * 30
    assert fs["gold_vendas_5min"]["economia_mensal"] == pytest.approx(money(esperado, 30, cfg))
    assert fs["gold_vendas_5min"]["custo_base_mensal"] == pytest.approx(money(300, 30, cfg))
    assert fs["gold_resumo_5min"]["economia_mensal"] > fs["gold_vendas_5min"]["economia_mensal"]


def test_desconta_a_migracao_do_c02(cfg, th):
    rows = fluxo_preset()
    rows["c45_produtores.sql"][2] = prod("33", "gold_vendas_5min", custo=0.0, custo_ap_usd=300.0)
    c = ctx(cfg, th)
    f = {x["objeto_nome"]: x for x in checks5.C45().evaluate(c, rows)}["gold_vendas_5min"]
    assert f["custo_base_mensal"] == pytest.approx(money(300 * c.razao_jobs_ap(), 30, cfg)), "base = direto + all-purpose × razão"


def test_esporadico_vira_diario_com_confianca_baixa_e_trava(cfg, th):
    rows = fluxo_preset()
    rows["c45_linhagem.sql"][-3] = lei("DASHBOARD", "painel-vendas", "c.gold.vendas", 3, 600)
    _, fs, fl = avaliar(cfg, th, rows)
    x = fl["gold_vendas_5min"]
    assert x["necessaria_min"] == th["C45"]["necessidade_esporadica_min"] and x["esporadico"] and x["confianca"] == "baixa"
    f = fs["gold_vendas_5min"]
    assert any(t["k"] == "confianca_baixa" for t in f["travas"])
    motor = actions.Motor(cfg, MemoryStore(), FakeWorkspace().read, FakeExecutor(FakeWorkspace()), HUB)
    d = motor.disponibilidade(f)
    assert not d["automatico"] and any(m["k"] == "confianca_baixa" for m in d["motivos"]), "confiança baixa bloqueia o automático"


def test_ramo_sem_consumidor_nao_limita_e_produtor_sem_consumidor_nao_tem_economia(cfg, th):
    rows = fluxo_preset()
    rows["c45_linhagem.sql"].append(esc("33", "c.gold.vendas_backup"))
    rows["c45_linhagem.sql"] += [esc("40", "c.gold.orfa")]
    rows["c45_produtores.sql"].append(prod("40", "orfa_5min"))
    _, fs, fl = avaliar(cfg, th, rows)
    assert fl["gold_vendas_5min"]["sugestao_min"] == 60 and fl["gold_vendas_5min"]["ramos_sem_consumidor"] == 1
    assert fl["gold_vendas_5min"]["confianca"] == "media"
    o = fs["orfa_5min"]
    assert fl["orfa_5min"]["status"] == "sem_consumidor" and o["economia_mensal"] == 0 and o["acao"] is None and o["confianca"] == "baixa"


def test_consumidor_em_outro_workspace_conta(cfg, th):
    rows = fluxo_preset()
    rows["c45_linhagem.sql"].append(lei("DASHBOARD", "painel-outro-ws", "c.gold.resumo", 600, 30, ws="999"))
    _, _, fl = avaliar(cfg, th, rows)
    assert fl["gold_resumo_5min"]["sugestao_min"] == 30 and fl["gold_resumo_5min"]["binding"]["nome"] == "painel-outro-ws"


def test_continuo_usa_custo_hora_e_fica_limitado_sem_economia(cfg, th):
    rows = {"c45_linhagem.sql": [esc("p1", "c.bronze.t", tipo="PIPELINE", p50=1), lei("DASHBOARD", "d", "c.bronze.t", 720, 60)],
            "c45_produtores.sql": [prod("p1", "dlt_stream", tipo="pipeline", custo=720.0, continuo=True, execucoes=None,
                                        p50=None, horas=0)]}
    _, fs, fl = avaliar(cfg, th, rows)
    x = fl["dlt_stream"]
    assert x["continuo"] and x["sugestao_min"] == 60 and "Streaming contínuo" in fs["dlt_stream"]["titulo"]["pt-BR"]
    novo = 24 * th["C45"]["minutos_execucao_continuo"] / 60 * (720 / (24 * 30)) * 30
    assert fs["dlt_stream"]["economia_mensal"] == pytest.approx(money(720 - novo, 30, cfg))
    assert fs["dlt_stream"]["acao"] is None, "contínuo: só passo a passo (muda o código do stream)"
    rows["c45_linhagem.sql"][1] = lei("DASHBOARD", "d", "c.bronze.t", 8640, 5)
    _, fs2, fl2 = avaliar(cfg, th, rows)
    assert fl2["dlt_stream"]["status"] == "limitado" and not fs2, "5 min em execuções de 10 min não reduz o custo do contínuo"


def test_rajada_sem_reducao_de_execucoes_fica_limitada(cfg, th):
    rows = {"c45_linhagem.sql": [esc("p2", "c.silver.x", tipo="PIPELINE", sessoes=840, p50=4), lei("GENIE", "g", "c.silver.x", 1440, 31)],
            "c45_produtores.sql": [prod("p2", "medallion", tipo="pipeline", execucoes=None, p50=None, horas=0)]}
    _, fs, fl = avaliar(cfg, th, rows)
    assert fl["medallion"]["status"] == "limitado" and not fs, "28 execuções/dia (média de 51 min) já atendem 31 min"


def test_linhagem_truncada_baixa_a_confianca_so_onde_perdeu_aresta(cfg, th):
    t = copy.deepcopy(th)
    t["C45"]["max_arestas"] = len(fluxo_preset()["c45_linhagem.sql"])
    _, inteiro, _ = avaliar(cfg, t, fluxo_preset())
    _, base, _ = avaliar(cfg, th, fluxo_preset())
    assert {k: f["confianca"] for k, f in inteiro.items()} == {k: f["confianca"] for k, f in base.items()}, \
        "no limite, mas sem tabela cortada: a confiança não muda"
    rows = fluxo_preset()
    for r in rows["c45_linhagem.sql"]:
        r["arestas_tabela"] = 99  # toda tabela tinha mais arestas do que vieram
    _, fs, _ = avaliar(cfg, t, rows)
    assert all(f["confianca"] == "baixa" for f in fs.values())


def test_profundidade_maxima_trata_leitor_como_final(cfg, th):
    t = copy.deepcopy(th)
    t["C45"]["profundidade_max"] = 1
    _, _, fl = avaliar(cfg, t, fluxo_preset())
    assert fl["raw_5min"]["truncado"] and fl["raw_5min"]["confianca"] == "baixa"


def test_job_que_so_le_e_consumidor_final_no_diagrama(cfg, th):
    rows = fluxo_preset()
    rows["c45_linhagem.sql"].append(lei("JOB", "77", "c.gold.resumo", 30, 1440))
    c, _, fl = avaliar(cfg, th, rows)
    n = c.saidas["C45"]["nos"]["job:77"]
    assert n["tipo"] == "consumidor" and n["necessaria_min"] == 1440 and n["nome"] == "77"
    assert "1 vez por dia" in fl["gold_resumo_5min"]["explicacao"]["pt-BR"] and "once a day" in fl["gold_resumo_5min"]["explicacao"]["en"]


def test_no_consumidor_mostra_a_aresta_mais_exigente(cfg, th):
    rows = fluxo_preset()
    rows["c45_linhagem.sql"] += [lei("USUARIO", "ana@x", "c.gold.resumo", 2, 3), lei("USUARIO", "ana@x", "c.gold.vendas", 600, 45)]
    c, _, _ = avaliar(cfg, th, rows)
    n = c.saidas["C45"]["nos"]["usuario:ana@x"]
    assert n["necessaria_min"] == 45 and not n["esporadico"], "2 leituras seguidas não fazem do usuário um consumidor de 3 min"


def test_bi_externo_pelo_query_history(cfg, th):
    rows = fluxo_preset()
    rows["c45_linhagem.sql"].append(lei("USUARIO", "svc-bi@aurora.example", "c.gold.resumo", 900, 30))
    rows["c45_consultas.sql"] = [{"tabela": "c.gold.resumo", "created_by": "svc-bi@aurora.example", "client_application": "PowerBI", "consultas": 900}]
    c, _, fl = avaliar(cfg, th, rows)
    assert fl["gold_resumo_5min"]["binding"]["subtipo"] == "BI_EXTERNO" and "PowerBI" in fl["gold_resumo_5min"]["binding"]["nome"]


def test_sugestao_e_status_puros(th):
    t = th["C45"]
    assert checks5.sugestao(5, 60, t) == 60 and checks5.sugestao(5, 59, t) == 30 and checks5.sugestao(55, 60, t) is None
    assert checks5.sugestao(None, 14, t, continuo=True) == 5 and checks5.sugestao(5, None, t) is None
    assert checks5.status_no(5, 60, 60) == "oportunidade" and checks5.status_no(5, 5, None) == "limitado"
    assert checks5.status_no(1440, 2000, None) == "ok" and checks5.status_no(5, None, None) == "sem_consumidor"
    assert checks5.cad_txt(1440) == "diária" and checks5.cad_txt(90, "en") == "1.5 h" and checks5.cad_txt(None, continuo=True) == "contínuo"


# --------------------------------------------------------------------------- cascata e conciliação

def test_cascata_mesma_alavanca_fica_com_a_maior():
    fs = [{"id": "a", "check_id": "C06", "economia_mensal": 900, "custo_ref": "job:1", "custo_base_mensal": 1000},
          {"id": "b", "check_id": "C45", "economia_mensal": 950, "custo_ref": "job:1", "custo_base_mensal": 1000},
          {"id": "c", "check_id": "C22", "economia_mensal": 700, "custo_ref": "job:1", "custo_base_mensal": 1000}]
    cas = cascata(fs)
    assert cas["por_achado"] == {"a": 0.0, "b": 950, "c": 0.0} and cas["liquido"] == 950


def test_conciliacao_zera_c06_que_quebraria_consumidor(cfg, th):
    _, _, fl = avaliar(cfg, th, fluxo_preset())
    fluxos = list(fl.values())
    c06 = {"id": "x", "check_id": "C06", "origem": "sintetico", "custo_ref": "job:35", "economia_mensal": 800.0, "prioridade": 200,
           "extra": {"cadencia_alvo_min": 30}, "travas": [], "resumo": {"pt-BR": "r", "en": "r"}}
    c22_ok = {"id": "y", "check_id": "C22", "origem": "sintetico", "custo_ref": "job:34", "economia_mensal": 500.0, "prioridade": 1,
              "extra": {}, "travas": [], "resumo": {"pt-BR": "r", "en": "r"}}
    assert checks5.conciliar([c06, c22_ok], fluxos) == 1
    assert c06["economia_mensal"] == 0 and c06["extra"]["c45"]["economia_original"] == 800 and c06["travas"][0]["k"] == "consumidor_limita"
    assert "monitor-ruptura" in c06["resumo"]["pt-BR"] and c22_ok["economia_mensal"] == 500, "30 min atende o Genie diário: fica"


def test_c22_de_pipeline_usa_o_tipo_no_custo_ref(cfg, th):
    from rules import checks
    c = ctx(cfg, th)
    row = {"tabela": "c.bronze.p", "workspace_id": "102", "produtor_tipo": "PIPELINE", "produtor_id": "p-9", "produtor_nome": "dlt",
           "escritas_janela": 8640, "escritas_periodo": 8640, "dias_com_escrita": 30, "leituras_janela": 30, "leituras_periodo": 30,
           "leitores_distintos": 1, "ativos_bi_e_genie": 1, "pipelines_consumidores": 0, "custo_produtor_usd": 500, "custo_produtor_ap_usd": 0,
           "tabelas_do_produtor": 1}
    f = checks.C07().evaluate(c, {"c07_tabelas.sql": [row]})[0]
    assert f["check_id"] == "C22" and f["custo_ref"] == "pipeline:p-9", "mesma chave do C45 e do C41 para pipelines"


# --------------------------------------------------------------------------- ação ajustar_agendamento

def test_cron_cadencia_mantem_a_fase():
    assert actions.cron_cadencia(60, "0 3/5 * * * ?") == "0 3 * * * ?"
    assert actions.cron_cadencia(15, "30 7/5 * * * ?") == "30 7/15 * * * ?"
    assert actions.cron_cadencia(120, "0 0/5 * * * ?") == "0 0 0/2 * * ?"
    assert actions.cron_cadencia(1440, "0 0/5 * * * ?", hora_leitura=9) == "0 0 8 * * ?"
    with pytest.raises(ValueError):
        actions.cron_cadencia(45)


class WSAgenda(FakeWorkspace):
    def __init__(self):
        super().__init__()
        self.jobs["933"] = {"job_id": 933, "creator_user_name": "dono@x", "settings": {
            "name": "les-demo-gold-vendas", "tags": {"les_demo": "true"},
            "schedule": {"quartz_cron_expression": "0 0/5 * * * ?", "timezone_id": "America/Sao_Paulo", "pause_status": "UNPAUSED"},
            "tasks": [{"task_key": "main", "notebook_task": {"notebook_path": "/x"}}]}}
        self.jobs["934"] = {"job_id": 934, "creator_user_name": "dono@x", "settings": {
            "name": "les-demo-periodico", "tags": {"les_demo": "true"},
            "trigger": {"periodic": {"interval": 1, "unit": "HOURS"}, "pause_status": "UNPAUSED"}}}
        self.jobs["935"] = {"job_id": 935, "creator_user_name": "dono@x", "settings": {
            "name": "les-demo-continuo", "tags": {"les_demo": "true"}, "continuous": {"pause_status": "UNPAUSED"}}}

    def read(self, host, method, path, **kw):
        if path == "/api/2.2/jobs/runs/list":
            return {"runs": []}
        return super().read(host, method, path, **kw)


def fagenda(jid, atual=5, novo=60, need=60, **extra):
    return {"id": f"f-{jid}", "check_id": "C45", "workspace_id": "1", "workspace_nome": "hub", "workspace_url": HUB,
            "objeto_tipo": "job", "objeto_id": jid, "objeto_nome": jid, "titulo": {"pt-BR": "t", "en": "t"}, "origem": "real",
            "acao": {"tipo": "ajustar_agendamento", "params": {"atual_min": atual, "novo_min": novo, "necessaria_min": need,
                                                               "hora_primeira_leitura": 8}},
            "travas": [], "extra": {"les_demo": True, "binding": {"subtipo": "DASHBOARD", "nome": "painel-vendas", "consumida_min": 60},
                                    "caminho": ["gold_vendas", "c.gold.vendas", "painel-vendas"], **extra}}


def test_ajustar_agendamento_dry_run_aprovacao_aplicacao_e_reversao(cfg):
    ws = WSAgenda()
    motor = actions.Motor(cfg, MemoryStore(), ws.read, FakeExecutor(ws), HUB)
    ch = motor.dry_run(fagenda("933"), {}, PESSOA)
    assert ch["estado"] == "proposta" and ch["risco"] == "medio" and ch["exige_aprovacao"]
    assert ch["diff"] == [{"campo": "schedule.quartz_cron_expression", "antes": "0 0/5 * * * ?", "depois": "0 0 * * * ?"}]
    assert any("288 → 24" in i["pt-BR"] for i in ch["impacto"]) and any("painel-vendas" in i["en"] for i in ch["impacto"])
    ch = motor.confirmar(ch["change_id"], PESSOA)
    assert ch["estado"] == "aguardando_aprovacao" and ws.writes == [], "risco médio: aprovação obrigatória"
    ch = motor.aprovar(ch["change_id"], PESSOA, {"usuario", "aprovador"})
    assert ch["estado"] == "aplicada", ch["resultado"]
    s = ws.jobs["933"]["settings"]
    assert s["schedule"] == {"quartz_cron_expression": "0 0 * * * ?", "timezone_id": "America/Sao_Paulo", "pause_status": "UNPAUSED"}
    assert ws.writes[-1][3]["new_settings"] == {"schedule": s["schedule"]} and s["tasks"][0]["task_key"] == "main", "só o schedule muda"
    ch = motor.reverter(ch["change_id"], PESSOA)
    assert ch["estado"] == "revertida" and ws.jobs["933"]["settings"]["schedule"]["quartz_cron_expression"] == "0 0/5 * * * ?"


def test_ajustar_agendamento_nunca_passa_da_necessaria(cfg):
    ws = WSAgenda()
    motor = actions.Motor(cfg, MemoryStore(), ws.read, FakeExecutor(ws), HUB)
    with pytest.raises(ValueError, match="cadência necessária"):
        motor.dry_run(fagenda("933"), {"minutos": 120}, PESSOA)
    with pytest.raises(ValueError, match="cadência-padrão"):
        motor.dry_run(fagenda("933"), {"minutos": 45}, PESSOA)
    ch = motor.dry_run(fagenda("933"), {"minutos": 30}, PESSOA)
    assert ch["diff"][0]["depois"] == "0 0/30 * * * ?", "pode escolher uma cadência menor que a necessária"


def test_ajustar_agendamento_travas(cfg):
    ws = WSAgenda()
    motor = actions.Motor(cfg, MemoryStore(), ws.read, FakeExecutor(ws), HUB)
    ws.jobs["933"]["settings"]["deployment"] = {"kind": "BUNDLE"}
    assert motor.dry_run(fagenda("933"), {}, PESSOA)["bloqueios"][0]["k"] == "bundle"
    ws.jobs["933"]["settings"].pop("deployment")
    ws.jobs["933"]["settings"]["tags"] = {}
    ch = motor.dry_run(fagenda("933"), {}, PESSOA)
    assert ch["estado"] == "bloqueada" and any(b["k"] == "demo_tag" for b in ch["bloqueios"]), "demo: só les_demo=true"
    assert any(b["k"] == "continuo" for b in motor.dry_run(fagenda("935"), {}, PESSOA)["bloqueios"])
    ws.jobs["936"] = {"job_id": 936, "settings": {"name": "manual", "tags": {"les_demo": "true"}}}
    assert any(b["k"] == "sem_agendamento" for b in motor.dry_run(fagenda("936"), {}, PESSOA)["bloqueios"])
    ws.jobs["933"]["settings"]["tags"] = {"les_demo": "true"}
    ws.jobs["933"]["settings"]["schedule"]["pause_status"] = "PAUSED"
    assert any(b["k"] == "pausado" for b in motor.dry_run(fagenda("933"), {}, PESSOA)["bloqueios"])
    assert ws.writes == []


def test_ajustar_agendamento_gatilho_periodico(cfg):
    ws = WSAgenda()
    motor = actions.Motor(cfg, MemoryStore(), ws.read, FakeExecutor(ws), HUB)
    ch = motor.dry_run(fagenda("934", atual=60, novo=360, need=400), {}, PESSOA)
    assert ch["diff"] == [{"campo": "trigger.periodic", "antes": {"interval": 1, "unit": "HOURS"}, "depois": {"interval": 6, "unit": "HOURS"}}]
    ch = motor.aprovar(motor.confirmar(ch["change_id"], PESSOA)["change_id"], PESSOA, {"aprovador"})
    assert ch["estado"] == "aplicada" and ws.jobs["934"]["settings"]["trigger"]["periodic"] == {"interval": 6, "unit": "HOURS"}


def test_ajustar_agendamento_simulado_para_objeto_sintetico(cfg):
    ws = WSAgenda()
    motor = actions.Motor(cfg, MemoryStore(), ws.read, FakeExecutor(ws), HUB)
    f = {**fagenda("9100000000033"), "workspace_url": "https://varejo.example", "origem": "sintetico"}
    ch = motor.dry_run(f, {}, PESSOA)
    assert ch["simulado"] and ch["diff"][0]["antes"] == "0 0/5 * * * ?" and ch["diff"][0]["depois"] == "0 0 * * * ?"


# --------------------------------------------------------------------------- endpoints

def _scan_c45(cfg, th, fonte="sintetico"):
    c, fs, _ = avaliar(cfg, th, fluxo_preset())
    t = c.saidas["C45"]
    return {"scan_id": f"s-{fonte}", "fonte": fonte, "workspaces": ["102"], "dias": 30, "status": {}, "findings": list(fs.values()),
            "tempestividade": {"fluxos": t["fluxos"], "nos": {"sintetico": t["nos"]}, "arestas": {"sintetico": t["arestas"]},
                               "truncado": {"sintetico": False}}}


def test_endpoints_lista_grafo_e_fonte(monkeypatch, cfg, th):
    import app as A
    from fastapi import HTTPException

    st = MemoryStore()
    st.save_scan(_scan_c45(cfg, th))
    monkeypatch.setattr(A, "STORE", st)
    monkeypatch.setattr(A, "pessoa", lambda request, papel="usuario": None)
    monkeypatch.setattr(A, "_fonte", lambda v: v)
    lista = A.tempestividade(None, "sintetico")
    por = {f["produtor_nome"]: f for f in lista["fluxos"]}
    assert por["gold_vendas_5min"]["status"] == "oportunidade" and "ids" not in por["gold_vendas_5min"]
    assert por["gold_vendas_5min"]["economia_cascata"] == pytest.approx(por["gold_vendas_5min"]["economia_mensal"])
    assert por["raw_5min"]["status"] == "limitado" and lista["limiares"]["sessao_min"] == 3
    g = A.tempestividade_grafo(por["raw_5min"]["chave"], None, "sintetico")
    nos = {n["id"]: n for n in g["nos"]}
    assert nos["query:monitor-ruptura"]["binding"] and nos["query:monitor-ruptura"]["status"] == "limitado"
    assert nos["job:31"]["raiz"] and nos["genie:genie-diretoria"]["status"] == "ok" and not nos["genie:genie-diretoria"]["caminho"]
    cam = [(e["de"], e["para"]) for e in g["arestas"] if e["caminho"]]
    assert ("tabela:c.gold.ruptura", "query:monitor-ruptura") in cam and len(cam) == 6
    with pytest.raises(HTTPException):
        A.tempestividade_grafo("nao-existe", None, "sintetico")
    with pytest.raises(HTTPException):
        A.tempestividade(None, "real")
    latest = A.latest(None, "sintetico")["scan"]
    assert "tempestividade" not in latest and latest["tempestividade_n"] == len(lista["fluxos"])
    assert any(f["check_id"] == "C45" for f in latest["findings"]) and any(p["check_id"] == "C45" for p in latest["matriz"]["pontos"])


def test_mapa_do_workspace_e_nomes_pela_api(monkeypatch, cfg, th):
    import app as A

    st = MemoryStore()
    scan = _scan_c45(cfg, th, "real")
    t = scan["tempestividade"]
    t["nos"] = {"real": t["nos"]["sintetico"]}
    t["arestas"] = {"real": t["arestas"]["sintetico"]}
    for f in t["fluxos"]:
        f["origem"] = "real"
    t["nos"]["real"]["dashboard:painel-vendas"]["subtipo"] = "DASHBOARD"
    st.save_scan(scan)
    monkeypatch.setattr(A, "STORE", st)
    monkeypatch.setattr(A, "pessoa", lambda request, papel="usuario": None)
    monkeypatch.setattr(A, "_fonte", lambda v: v)
    monkeypatch.setattr(A, "_NOMES_CONSUMIDOR", {})
    chamadas = []

    class R:
        def api(self, method, path, **kw):
            chamadas.append(path)
            if "lakeview" in path:
                return {"display_name": "Vendas por hora"}
            raise A.DatabricksError(403, "sem permissão")

    monkeypatch.setattr(A, "READER", R())
    m = A.tempestividade_mapa(None, "real", "102")
    ids = {n["id"] for n in m["nos"]}
    assert {"tabela:c.gold.vendas", "tabela:c.gold.ruptura", "genie:genie-diretoria"} <= ids, "todos os fluxos do workspace"
    assert len(m["produtores"]) == 5 and all(e["de"] in ids and e["para"] in ids for e in m["arestas"])
    assert next(n for n in m["nos"] if n["id"] == "dashboard:painel-vendas")["nome"] == "Vendas por hora"
    assert next(n for n in m["nos"] if n["id"] == "genie:genie-diretoria")["nome"] == "genie-diretoria", "sem acesso: fica o id"
    assert A.tempestividade_mapa(None, "real", "999")["nos"] == []
    chave = next(f["chave"] for f in t["fluxos"] if f["produtor_nome"] == "gold_vendas_5min")
    g = A.tempestividade_grafo(chave, None, "real")
    assert g["binding"]["nome"] == "Vendas por hora" and "Vendas por hora" in g["explicacao"]["pt-BR"]
    assert sum("lakeview" in c for c in chamadas) == 1, "nome em cache"
    assert A.tempestividade(None, "real")["fluxos"][0]["binding"]


def test_corte_da_linhagem_marca_so_as_tabelas_que_perderam_arestas():
    from rules.checks5 import construir, passa_por, tabelas_cortadas

    def aresta(evento, ent, tabela, total):
        return {"evento": evento, "ent_tipo": "JOB", "ent_id": ent, "tabela": tabela, "workspace_id": "1", "sessoes": 10,
                "dias": 10, "p50_min": 5, "p90_min": 9, "ultima": None, "ultimas": [], "horas": {}, "usuarios": 0,
                "exemplos_usuarios": [], "arestas_tabela": total}
    # compra tinha 3 leitores e só o mais frequente coube no limite; cliente veio inteira.
    rows = [aresta("escrita", "p1", "raw.compra", 1), aresta("leitura", "ctx", "raw.compra", 3),
            aresta("escrita", "p2", "raw.cliente", 1), aresta("leitura", "ctx2", "raw.cliente", 1)]
    cortadas = tabelas_cortadas(rows)
    assert cortadas == {"tabela:raw.compra"}
    g = construir(rows)
    assert passa_por(g, "job:p1", cortadas) and not passa_por(g, "job:p2", cortadas)
    assert "job:ctx" in g.saidas["tabela:raw.compra"], "o leitor mais frequente continua: a tabela não fica sem consumidor"


def test_sql_da_linhagem_corta_por_tabela_e_nao_por_evento():
    import os
    from rules.engine import SQL_DIR
    with open(os.path.join(SQL_DIR, "c45_linhagem.sql")) as fh:
        sql = fh.read()
    assert "PARTITION BY evento, tabela ORDER BY sessoes DESC" in sql and "ORDER BY a.rk" in sql
    assert "ORDER BY a.evento, a.sessoes DESC" not in sql, "ordenar por evento deixa todas as leituras para depois do limite"


def test_dag_do_airflow_vira_um_produtor_com_cadencia(cfg, th):
    """SUBMIT_RUN: um job_id por disparo. Agrupado por DAG (run_name), o passo do Airflow é um produtor só, com cadência
    de hora em hora, leitor diário e achado que aponta a mudança para o agendamento do DAG."""
    dag = "102:cb_vendas.ingest_compra"
    rows = {"c45_linhagem.sql": [esc(dag, "c.raw.compra", sessoes=720, p50=60, tipo="DAG"),
                                 lei("DASHBOARD", "d1", "c.raw.compra", 30, 1440)],
            "c45_produtores.sql": [prod(dag, "cb_vendas.ingest_compra", tipo="dag", trigger="EXTERNO", execucoes=720, p50=60)],
            "c45_consultas.sql": []}
    c, fs, fl = avaliar(cfg, th, rows)
    f = fs["cb_vendas.ingest_compra"]
    assert f["objeto_tipo"] == "dag" and f["extra"]["sugestao_min"] > 60
    assert any(t["k"] == "orquestrador_externo" for t in f["travas"]) and f["acao"] is None
    assert c.saidas["C45"]["dags"] == {"produtores": 1, "execucoes_media": 720.0}


def test_sql_agrupa_submit_run_por_dag(cfg):
    from rules.engine import render
    for nome in ("c45_linhagem.sql", "c45_produtores.sql"):
        sql = render(nome, cfg, "real")
        assert "run_type = 'SUBMIT_RUN'" in sql and ":regex_run_name" in sql and "dag_id" in sql, nome


def test_ramo_sem_consumidor_tira_a_acao_automatica(cfg, th):
    rows = fluxo_preset()
    rows["c45_linhagem.sql"].append(esc("33", "c.gold.exportacao_parceiro"))  # ninguém lê pela linhagem (ex.: Delta Sharing)
    _, fs, _ = avaliar(cfg, th, rows)
    f = fs["gold_vendas_5min"]
    assert f["acao"] is None and any(t["k"] == "ramo_sem_consumidor" for t in f["travas"])


def _scan_de(c, fs, fonte="sintetico"):
    t = c.saidas["C45"]
    return {"scan_id": f"s-{fonte}", "fonte": fonte, "workspaces": ["102"], "dias": 30, "status": {}, "findings": list(fs.values()),
            "tempestividade": {"fluxos": t["fluxos"], "nos": {"sintetico": t["nos"]}, "arestas": {"sintetico": t["arestas"]},
                               "truncado": {"sintetico": False}}}


def test_consumidor_que_limita_mostra_a_leitura_na_tabela_do_fluxo(monkeypatch, cfg, th):
    """Bernardo lê outra tabela a cada 4 min, mas a do fluxo só 3 vezes: no fluxo ele é esporádico (sugestão diária),
    e o cartão não pode dizer "lê a cada ~4 min · limita a cadência"."""
    import app as A
    lin = [esc("41", "c.gold.ebit", sessoes=730, p50=59), lei("USUARIO", "bernardo", "c.gold.ebit", 3, 4, dias=1),
           esc("42", "c.gold.outra"), lei("USUARIO", "bernardo", "c.gold.outra", 8000, 4)]
    rows = {"c45_linhagem.sql": lin, "c45_produtores.sql": [prod("41", "motor", execucoes=730, p50=59), prod("42", "outra")],
            "c45_consultas.sql": []}
    c, fs, fl = avaliar(cfg, th, rows)
    b = fl["motor"]["binding"]
    assert fl["motor"]["sugestao_min"] == 1440 and b["esporadico"] and b["sessoes"] == 3 and b["tabela"] == "c.gold.ebit"
    no_global = c.saidas["C45"]["nos"][b["id"]]
    assert not no_global["esporadico"] and no_global["consumida_min"] == 4, "o nó guarda a leitura em todas as tabelas"
    st = MemoryStore()
    st.save_scan(_scan_de(c, fs))
    monkeypatch.setattr(A, "STORE", st)
    monkeypatch.setattr(A, "pessoa", lambda request, papel="usuario": None)
    monkeypatch.setattr(A, "_fonte", lambda v: v)
    g = A.tempestividade_grafo(fl["motor"]["chave"], None, "sintetico")
    nb = next(n for n in g["nos"] if n["id"] == b["id"])
    assert nb["binding"] and nb["esporadico"] and nb["sessoes_binding"] == 3 and nb["tabela_binding"] == "c.gold.ebit"
    assert nb["necessaria_min"] == 1440


def test_consumidor_que_limita_em_analise_antiga_usa_o_esporadico_do_fluxo():
    import app as A
    velho = {"binding": {"id": "usuario:x", "consumida_min": 4, "p90_min": 9, "horas": {}}, "esporadico": True, "necessaria_min": 1440}
    out = A._estat_binding(velho)
    assert out["esporadico"] and out["necessaria_min"] == 1440 and "sessoes_binding" not in out


def test_no_da_tabela_leva_os_escritores_do_grafo_inteiro(cfg, th):
    c, _, _ = avaliar(cfg, th, fluxo_preset())
    nos = c.saidas["C45"]["nos"]
    esc_ = nos["tabela:c.gold.vendas"]["escritores"]
    assert [(e["id"], e["nome"], e["cad_atual_min"], e["continuo"]) for e in esc_] == [("job:33", "gold_vendas_5min", 5.0, False)]


def test_consumidor_que_limita_fica_no_diagrama_quando_o_fluxo_passa_do_limite_de_nos(cfg, th):
    th = copy.deepcopy(th)
    th["C45"]["nos_max"] = 3
    c, _, fl = avaliar(cfg, th, fluxo_preset())
    f = fl["raw_5min"]
    assert f["parcial"] and f["binding"]["id"] == "query:monitor-ruptura"
    assert f["ids"][0] == "job:31" and set(f["caminho"]) <= set(f["ids"])
    assert "query:monitor-ruptura" in c.saidas["C45"]["nos"] and f["consumidores"] >= 1


@pytest.mark.parametrize("name,col", [("c45_linhagem.sql", "alvo"), ("c07_tabelas.sql", "target_table_full_name")])
def test_linhagem_ignora_tabelas_internas(cfg, name, col):
    sql = render(name, cfg, "real")
    assert f"element_at(split({col}, '\\\\.'), -1) NOT LIKE '\\\\_\\\\_%'" in sql
    assert "event\\\\_log\\\\_%" in sql and f"{col} NOT LIKE '\\\\_\\\\_databricks\\\\_internal%'" in sql and "{%" not in sql
    assert f"{col} NOT LIKE '%.\\\\_\\\\_%.%'" in sql and f"element_at(split({col}, '\\\\.'), 1) <> 'system'" in sql, \
        "system.__internal_lakewatch.* é interna"


def test_no_da_tabela_diz_quantos_leitores_a_linhagem_tinha_antes_do_corte(cfg, th):
    rows = fluxo_preset()
    for r in rows["c45_linhagem.sql"]:
        if r["evento"] == "leitura" and r["tabela"] == "c.gold.vendas":
            r["arestas_tabela"] = 5
    c, _, _ = avaliar(cfg, th, rows)
    nos = c.saidas["C45"]["nos"]
    assert nos["tabela:c.gold.vendas"]["leitores"] == 1 and nos["tabela:c.gold.vendas"]["leitores_linhagem"] == 5
    assert nos["tabela:c.gold.ruptura"]["leitores_linhagem"] == nos["tabela:c.gold.ruptura"]["leitores"] == 1


def test_produtor_sem_escrita_ha_dias_fica_parado_e_nao_vira_achado(cfg, th):
    rows = fluxo_preset()
    for r in rows["c45_linhagem.sql"]:
        r["ultima"] = "2026-12-08T10:00:00Z"
        if r["evento"] == "escrita" and r["ent_id"] == "33":
            r["ultima"] = "2026-11-20T10:00:00Z"   # gold_vendas_5min desligado há 18 dias
    c, fs, fl = avaliar(cfg, th, rows)
    assert fl["gold_vendas_5min"]["status"] == "parado" and fl["gold_vendas_5min"]["sugestao_min"] is None
    assert "gold_vendas_5min" not in fs and "gold_resumo_5min" in fs
    assert fl["gold_vendas_5min"]["ultima_atividade"].startswith("2026-11-20")
    assert "desligado" in fl["gold_vendas_5min"]["explicacao"]["pt-BR"]
    assert c.saidas["C45"]["nos"]["job:33"]["status"] == "parado"
    # Parado e sem nenhum consumidor (escreve uma tabela que ninguém lê): não quebra a explicação.
    rows["c45_linhagem.sql"].append({**esc("36", "c.gold.orfa"), "ultima": "2026-11-01T10:00:00Z"})
    rows["c45_produtores.sql"].append(prod("36", "orfa_5min"))
    _, _, fl3 = avaliar(cfg, th, rows)
    assert fl3["orfa_5min"]["status"] == "parado" and "desligado" in fl3["orfa_5min"]["explicacao"]["pt-BR"]
    th2 = copy.deepcopy(th)
    th2["C45"]["dias_sem_execucao_parado"] = 30
    _, fs2, fl2 = avaliar(cfg, th2, rows)
    assert fl2["gold_vendas_5min"]["status"] == "oportunidade" and "gold_vendas_5min" in fs2


def test_sem_data_de_atividade_nao_marca_parado(cfg, th):
    _, fs, fl = avaliar(cfg, th, fluxo_preset())
    assert all(f["status"] != "parado" for f in fl.values()) and "gold_vendas_5min" in fs


def test_csv_da_tempestividade_tem_uma_linha_por_fluxo(monkeypatch, cfg, th):
    import csv as csvmod
    import io
    import app as A
    st = MemoryStore()
    st.save_scan(_scan_c45(cfg, th))
    monkeypatch.setattr(A, "STORE", st)
    monkeypatch.setattr(A, "pessoa", lambda request, papel="usuario": None)
    monkeypatch.setattr(A, "_fonte", lambda v: v)
    r = A.export_tempestividade(None, "sintetico")
    linhas = list(csvmod.DictReader(io.StringIO(r.body.decode("utf-8-sig"))))
    por = {x["produtor"]: x for x in linhas}
    assert len(linhas) == len(st.scans[-1]["tempestividade"]["fluxos"])
    v = por["gold_vendas_5min"]
    assert v["status"] == "oportunidade" and v["sugestao_min"] == "60.0" and v["consumidor_limitante"] == "painel-vendas"
    assert v["tabela_do_limitante"] == "c.gold.vendas" and v["achado_id"] and "Pode ir de" in v["explicacao"]
    assert "tempestividade-sintetico" in r.headers["content-disposition"]
