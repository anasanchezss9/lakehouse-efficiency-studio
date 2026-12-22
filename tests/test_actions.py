"""Fluxo de aplicar com mocks: dry-run, travas, aprovação, execução pelo SP executor,
auditoria e reversão. Nenhuma chamada sai da máquina."""

import copy

import pytest

import actions
from core import DatabricksError
from store import MemoryStore
from conftest import HUB

PESSOA = {"email": "ana@exemplo.com", "id": "u1"}
OUTRA = {"email": "bia@exemplo.com", "id": "u2"}


class FakeWorkspace:
    """Imita as APIs de cluster e job de um workspace."""

    def __init__(self):
        self.clusters = {
            "demo-ap": {"cluster_id": "demo-ap", "cluster_name": "les-demo-ap", "autotermination_minutes": 0,
                        "state": "TERMINATED", "custom_tags": {"les_demo": "true"}, "cluster_source": "UI"},
            "de-outra-pessoa": {"cluster_id": "de-outra-pessoa", "cluster_name": "time-x", "autotermination_minutes": 0,
                                "state": "TERMINATED", "custom_tags": {}, "cluster_source": "UI"},
        }
        self.jobs = {
            "501": {"job_id": 501, "creator_user_name": "dono@x", "settings": {
                "name": "les-demo-job-falha", "tags": {"les_demo": "true"}, "description": "Job de demo",
                "schedule": {"quartz_cron_expression": "0 0 */6 * * ?", "timezone_id": "UTC", "pause_status": "UNPAUSED"}}},
            "502": {"job_id": 502, "creator_user_name": "dono@x", "settings": {
                "name": "job-bundle", "tags": {"les_demo": "true"}, "deployment": {"kind": "BUNDLE"},
                "schedule": {"quartz_cron_expression": "0 0 * * * ?", "timezone_id": "UTC", "pause_status": "UNPAUSED"}}},
        }
        self.runs = {"501": [{"run_id": 1, "state": {"result_state": "FAILED", "state_message": "boom"}}]}
        self.warehouses = {
            "wh-demo": {"id": "wh-demo", "name": "les-demo-wh", "cluster_size": "2X-Small", "auto_stop_mins": 60, "state": "STOPPED",
                        "warehouse_type": "PRO", "enable_serverless_compute": True, "min_num_clusters": 1, "max_num_clusters": 1,
                        "tags": {"custom_tags": [{"key": "les_demo", "value": "true"}]}},
            "wh-outro": {"id": "wh-outro", "name": "time-x", "cluster_size": "Small", "auto_stop_mins": 120, "state": "RUNNING",
                         "warehouse_type": "PRO", "enable_serverless_compute": True, "tags": {}},
        }
        self.tables = {"cat.s.nao_lida": {"comment": "Tabela de demo", "table_type": "MANAGED", "owner": "x", "tags": {"les_demo": "true"}},
                       "cat.s.alheia": {"comment": "", "table_type": "MANAGED", "owner": "y", "tags": {}}}
        self.schemas = {"cat.po": {"enable_predictive_optimization": "DISABLE", "tags": {"les_demo": "true"}}}
        self.writes: list[tuple] = []

    def _sql(self, stmt, params):
        import re
        p = {x["name"]: x["value"] for x in params or []}
        if "information_schema.table_tags" in stmt:
            t = self.tables.get(f"cat.{p['s']}.{p['t']}", {})
            return {"status": {"state": "SUCCEEDED"}, "result": {"data_array": [[k, v] for k, v in t.get("tags", {}).items()]}}
        if "information_schema.schema_tags" in stmt:
            sc = self.schemas.get(f"cat.{p['s']}", {})
            return {"status": {"state": "SUCCEEDED"}, "result": {"data_array": [[k, v] for k, v in sc.get("tags", {}).items()]}}
        nome = lambda: re.search(r"TABLE ((?:`[^`]+`\.?)+)", stmt).group(1).replace("`", "")
        if stmt.startswith("ALTER TABLE") and "UNSET TAGS" in stmt:
            k = re.search(r"UNSET TAGS \('([^']+)'\)", stmt).group(1)
            self.tables[nome()]["tags"].pop(k, None)
        elif stmt.startswith("ALTER TABLE") and "SET TAGS" in stmt:
            k, v = re.search(r"SET TAGS \('([^']+)' = '([^']+)'\)", stmt).groups()
            self.tables[nome()]["tags"][k] = v
        elif stmt.startswith("COMMENT ON TABLE"):
            self.tables[nome()]["comment"] = p["c"]
        else:
            raise AssertionError(stmt)
        return {"status": {"state": "SUCCEEDED"}, "result": {}}

    def read(self, host, method, path, **kw):
        if path == "/api/2.0/sql/statements":
            assert kw["json"]["statement"].lstrip().upper().startswith("SELECT"), "leitor só faz SELECT"
            return self._sql(kw["json"]["statement"], kw["json"].get("parameters"))
        assert method == "GET", "leitura só com GET"
        p = kw.get("params", {})
        if path == "/api/2.2/jobs/list":
            return {"jobs": [copy.deepcopy(j) for j in self.jobs.values()]}
        if path.startswith("/api/2.0/sql/warehouses/"):
            w = self.warehouses.get(path.rsplit("/", 1)[1])
            if not w:
                raise DatabricksError(404, "RESOURCE_DOES_NOT_EXIST")
            return copy.deepcopy(w)
        if path.startswith("/api/2.1/unity-catalog/tables/"):
            t = self.tables.get(path.rsplit("/", 1)[1])
            if not t:
                raise DatabricksError(404, "TABLE_DOES_NOT_EXIST")
            return {k: v for k, v in t.items() if k != "tags"}
        if path.startswith("/api/2.1/unity-catalog/schemas/"):
            sc = self.schemas.get(path.rsplit("/", 1)[1])
            if not sc:
                raise DatabricksError(404, "SCHEMA_DOES_NOT_EXIST")
            return {"enable_predictive_optimization": sc["enable_predictive_optimization"],
                    "effective_predictive_optimization_flag": {"value": sc["enable_predictive_optimization"]}}
        if path == "/api/2.1/clusters/get":
            if p["cluster_id"] not in self.clusters:
                raise DatabricksError(400, "INVALID_PARAMETER_VALUE: Cluster does not exist")
            return copy.deepcopy(self.clusters[p["cluster_id"]])
        if path == "/api/2.2/jobs/get":
            if str(p["job_id"]) not in self.jobs:
                raise DatabricksError(400, "INVALID_PARAMETER_VALUE: Job does not exist")
            return copy.deepcopy(self.jobs[str(p["job_id"])])
        if path == "/api/2.2/jobs/runs/list":
            return {"runs": self.runs.get(str(p["job_id"]), [])}
        if path == "/api/2.0/policies/clusters/list":
            return {"policies": [{"policy_id": "pol-1", "name": "Workflows autoatendimento"}]}
        raise AssertionError(path)

    def write(self, host, method, path, change_id, **kw):
        if method == "GET":
            return self.read(host, method, path, **kw)
        self.writes.append((host, path, change_id, kw.get("json")))
        body = kw["json"]
        if path == "/api/2.1/clusters/update":
            c = self.clusters[body["cluster_id"]]
            for k in body["update_mask"].split(","):
                c[k] = body["cluster"][k]
        elif path == "/api/2.2/jobs/update":
            # Como a API real: o mapa de tags é mesclado, os demais campos de topo substituídos.
            s = self.jobs[str(body["job_id"])]["settings"]
            for k, v in copy.deepcopy(body["new_settings"]).items():
                s[k] = {**s.get(k, {}), **v} if k == "tags" else v
        elif path == "/api/2.2/jobs/reset":
            self.jobs[str(body["job_id"])]["settings"] = copy.deepcopy(body["new_settings"])
        elif path.endswith("/edit") and path.startswith("/api/2.0/sql/warehouses/"):
            w = self.warehouses[path.split("/")[-2]]
            assert body.get("name") and body.get("cluster_size"), "edit precisa da especificação completa"
            w.update(copy.deepcopy(body))
        elif path == "/api/2.0/sql/statements":
            return self._sql(body["statement"], body.get("parameters"))
        elif path.startswith("/api/2.1/unity-catalog/schemas/"):
            self.schemas[path.rsplit("/", 1)[1]]["enable_predictive_optimization"] = body["enable_predictive_optimization"]
        else:
            raise AssertionError(path)
        return {}


class FakeExecutor:
    def __init__(self, ws, hosts=(HUB,)):
        self.ws, self.hosts, self.client_id = ws, set(hosts), "exec-app-id"

    configured = True

    def enabled_for(self, host):
        return host in self.hosts

    def api(self, host, method, path, change_id, **kw):
        assert self.enabled_for(host)
        return self.ws.write(host, method, path, change_id, **kw)


def f_cluster(cid="demo-ap", host=HUB, travas=None):
    return {"id": f"f-{cid}", "check_id": "C03", "workspace_id": "1", "workspace_nome": "hub", "workspace_url": host,
            "objeto_tipo": "cluster", "objeto_id": cid, "objeto_nome": cid, "titulo": {"pt-BR": "t", "en": "t"},
            "acao": {"tipo": "definir_auto_termination", "params": {"minutos": 30, "atual": 0}},
            "travas": travas or [], "extra": {"tags": {}}}


def f_job(jid="501", host=HUB):
    return {"id": f"f-{jid}", "check_id": "C14", "workspace_id": "1", "workspace_nome": "hub", "workspace_url": host,
            "objeto_tipo": "job", "objeto_id": jid, "objeto_nome": "job", "titulo": {"pt-BR": "t", "en": "t"},
            "acao": {"tipo": "pausar_job", "params": {"falhas": 120}}, "travas": [], "extra": {}}


@pytest.fixture
def env(cfg, monkeypatch):
    monkeypatch.setenv("DATABRICKS_WAREHOUSE_ID", "wh-teste")
    ws = FakeWorkspace()
    store = MemoryStore()
    motor = actions.Motor(cfg, store, ws.read, FakeExecutor(ws), HUB)
    return ws, store, motor


def eventos(store):
    return [a["evento"] for a in reversed(store.list_audit())]


# ------------------------------------------------------------------ auto-termination

def test_auto_termination_ponta_a_ponta_com_reversao(env):
    ws, store, motor = env
    ch = motor.dry_run(f_cluster(), {"minutos": 30}, PESSOA)
    assert ch["estado"] == "proposta" and not ch["simulado"]
    assert ch["diff"] == [{"campo": "autotermination_minutes", "antes": 0, "depois": 30}]
    assert ws.writes == [], "dry-run nunca escreve"
    ch = motor.confirmar(ch["change_id"], PESSOA)
    assert ch["estado"] == "aplicada", ch["resultado"]
    assert ws.clusters["demo-ap"]["autotermination_minutes"] == 30
    assert ws.writes[0][2] == ch["change_id"], "o change_id vai no user agent do executor"
    assert ch["solicitante"]["email"] == ch["aprovador"]["email"] == PESSOA["email"]
    assert ch["executor"] == "exec-app-id"
    ch = motor.reverter(ch["change_id"], PESSOA)
    assert ch["estado"] == "revertida"
    assert ws.clusters["demo-ap"]["autotermination_minutes"] == 0
    assert eventos(store) == ["dry_run", "aprovada", "aplicada", "reversao_solicitada", "revertida"]


def test_demo_nao_toca_recurso_sem_tag_les_demo(env):
    ws, store, motor = env
    ch = motor.dry_run(f_cluster("de-outra-pessoa"), {}, PESSOA)
    assert ch["estado"] == "bloqueada"
    assert ch["bloqueios"][0]["k"] == "demo_tag"
    with pytest.raises(ValueError):
        motor.confirmar(ch["change_id"], PESSOA)
    assert ws.writes == []


def test_demo_reconfere_tag_antes_de_executar(env):
    ws, store, motor = env
    ch = motor.dry_run(f_cluster(), {}, PESSOA)
    ws.clusters["demo-ap"]["custom_tags"] = {}  # alguém tirou a tag depois do dry-run
    ch = motor.confirmar(ch["change_id"], PESSOA)
    assert ch["estado"] == "bloqueada" and ws.writes == []


def test_estado_mudou_desde_o_dry_run(env):
    ws, store, motor = env
    ch = motor.dry_run(f_cluster(), {}, PESSOA)
    ws.clusters["demo-ap"]["autotermination_minutes"] = 15
    ch = motor.confirmar(ch["change_id"], PESSOA)
    assert ch["estado"] == "bloqueada" and ch["bloqueios"][0]["k"] == "mudou" and ws.writes == []


def test_objeto_so_sintetico_vira_simulado(env):
    ws, store, motor = env
    ch = motor.dry_run(f_cluster("nao-existe"), {}, PESSOA)
    assert ch["simulado"] and ch["estado"] == "proposta"
    ch = motor.confirmar(ch["change_id"], PESSOA)
    assert ch["estado"] == "aplicada" and ch["executor"] == "simulado"
    assert ws.writes == []


def test_workspace_remoto_no_demo_vira_simulado(env):
    ws, store, motor = env
    ch = motor.dry_run(f_cluster(host="https://outro-ws"), {}, PESSOA)
    assert ch["simulado"]
    motor.confirmar(ch["change_id"], PESSOA)
    assert ws.writes == []


def test_cluster_ligado_exige_aceite_de_reinicio(env):
    ws, store, motor = env
    ws.clusters["demo-ap"]["state"] = "RUNNING"
    ch = motor.dry_run(f_cluster(), {}, PESSOA)
    with pytest.raises(ValueError, match="reinício"):
        motor.confirmar(ch["change_id"], PESSOA)
    assert motor.confirmar(ch["change_id"], PESSOA, aceite_reinicio=True)["estado"] == "aplicada"


def test_parametro_invalido(env):
    _, _, motor = env
    with pytest.raises(ValueError):
        motor.dry_run(f_cluster(), {"minutos": 5000}, PESSOA)


# ------------------------------------------------------------------ pausar job

def test_pausar_job_ponta_a_ponta_com_aviso_e_reversao(env):
    ws, store, motor = env
    ch = motor.dry_run(f_job(), {}, PESSOA)
    assert ch["estado"] == "proposta"
    assert ch["depois"]["schedule"]["pause_status"] == "PAUSED"
    assert "les-pausado" in ch["depois"]["tags"] and ch["change_id"] in ch["depois"]["description"]
    assert "120" in ch["mensagem_dono"]["pt-BR"]
    ch = motor.confirmar(ch["change_id"], PESSOA)
    assert ch["estado"] == "aplicada", ch["resultado"]
    s = ws.jobs["501"]["settings"]
    assert s["schedule"]["pause_status"] == "PAUSED" and s["schedule"]["quartz_cron_expression"] == "0 0 */6 * * ?"
    ch = motor.reverter(ch["change_id"], PESSOA)
    s = ws.jobs["501"]["settings"]
    assert ch["estado"] == "revertida"
    assert s["schedule"]["pause_status"] == "UNPAUSED" and "les-pausado" not in s["tags"]
    assert s["description"] == "Job de demo"


def test_pausar_job_de_bundle_bloqueado(env):
    ws, _, motor = env
    ch = motor.dry_run(f_job("502"), {}, PESSOA)
    assert ch["estado"] == "bloqueada" and ch["bloqueios"][0]["k"] == "bundle"
    assert ws.writes == []


def test_pausar_job_com_sucesso_recente_bloqueado(env):
    ws, _, motor = env
    ws.runs["501"].insert(0, {"run_id": 2, "state": {"result_state": "SUCCESS"}})
    ch = motor.dry_run(f_job(), {}, PESSOA)
    assert ch["estado"] == "bloqueada" and any(b["k"] == "sucesso_recente" for b in ch["bloqueios"])


# ------------------------------------------------------------------ configuração e papéis

def test_automatico_desligado_global_e_por_acao(env, cfg):
    ws, store, _ = env
    c = copy.deepcopy(cfg)
    c["modo_automatico"]["global"] = "desligado"
    m = actions.Motor(c, store, ws.read, FakeExecutor(ws), HUB)
    d = m.disponibilidade(f_cluster())
    assert not d["automatico"] and d["passo_a_passo"] and d["motivos"][0]["k"] == "desligado"
    with pytest.raises(actions.Blocked):
        m.dry_run(f_cluster(), {}, PESSOA)
    c = copy.deepcopy(cfg)
    c["modo_automatico"]["por_acao"]["pausar_job"] = "desligado"
    m = actions.Motor(c, store, ws.read, FakeExecutor(ws), HUB)
    assert not m.disponibilidade(f_job())["automatico"]
    assert m.disponibilidade(f_cluster())["automatico"]


def test_travas_estaticas_do_achado_desabilitam_automatico(env):
    _, _, motor = env
    trava = {"k": "terraform", "msg": {"pt-BR": "tf", "en": "tf"}}
    d = motor.disponibilidade(f_cluster(travas=[trava]))
    assert not d["automatico"] and trava in d["motivos"]


def test_acao_fora_do_catalogo_so_passo_a_passo(env):
    _, _, motor = env
    f = {**f_cluster(), "acao": {"tipo": "apagar_tabela", "params": {}}}
    d = motor.disponibilidade(f)
    assert d["passo_a_passo"] and not d["automatico"] and d["motivos"][0]["k"] == "sem_acao"


# ------------------------------------------------------------------ marco 2: ações de baixo risco

def _f(tipo, obj_tipo, obj_id, params=None, check="C05"):
    return {"id": f"f-{obj_id}", "check_id": check, "workspace_id": "1", "workspace_nome": "hub", "workspace_url": HUB,
            "objeto_tipo": obj_tipo, "objeto_id": obj_id, "objeto_nome": obj_id, "titulo": {"pt-BR": "t", "en": "t"},
            "acao": {"tipo": tipo, "params": params or {}}, "travas": [], "extra": {}}


def test_auto_stop_warehouse_ponta_a_ponta(env):
    ws, store, motor = env
    ch = motor.dry_run(_f("auto_stop_warehouse", "warehouse", "wh-demo", {"minutos": 10, "atual": 60}), {"minutos": 10}, PESSOA)
    assert ch["estado"] == "proposta" and ch["diff"] == [{"campo": "auto_stop_mins", "antes": 60, "depois": 10}]
    assert "_spec" not in ch["estado_lido"]
    ch = motor.confirmar(ch["change_id"], PESSOA)
    assert ch["estado"] == "aplicada", ch["resultado"]
    assert ws.warehouses["wh-demo"]["auto_stop_mins"] == 10 and ws.warehouses["wh-demo"]["name"] == "les-demo-wh"
    motor.reverter(ch["change_id"], PESSOA)
    assert ws.warehouses["wh-demo"]["auto_stop_mins"] == 60


def test_auto_stop_warehouse_sem_tag_bloqueado(env):
    ws, _, motor = env
    ch = motor.dry_run(_f("auto_stop_warehouse", "warehouse", "wh-outro"), {"minutos": 10}, PESSOA)
    assert ch["estado"] == "bloqueada" and ch["bloqueios"][0]["k"] == "demo_tag"
    with pytest.raises(ValueError):
        motor.dry_run(_f("auto_stop_warehouse", "warehouse", "wh-demo"), {"minutos": 1}, PESSOA)


def test_quarentena_tabela_marca_sem_apagar_e_reverte(env):
    ws, _, motor = env
    ch = motor.dry_run(_f("quarentena_tabela", "tabela", "cat.s.nao_lida", check="C08"), {}, PESSOA)
    assert ch["estado"] == "proposta"
    ch = motor.confirmar(ch["change_id"], PESSOA)
    assert ch["estado"] == "aplicada", ch["resultado"]
    t = ws.tables["cat.s.nao_lida"]
    assert "les_quarentena" in t["tags"] and t["comment"].startswith("[QUARENTENA") and "Tabela de demo" in t["comment"]
    assert all("DROP" not in (w[3] or {}).get("statement", "").upper() and "REVOKE" not in (w[3] or {}).get("statement", "").upper()
               for w in ws.writes)
    motor.reverter(ch["change_id"], PESSOA)
    assert "les_quarentena" not in t["tags"] and t["comment"] == "Tabela de demo"


def test_quarentena_tabela_alheia_bloqueada_e_nome_invalido(env):
    ws, _, motor = env
    ch = motor.dry_run(_f("quarentena_tabela", "tabela", "cat.s.alheia", check="C08"), {}, PESSOA)
    assert ch["estado"] == "bloqueada" and ws.writes == []
    with pytest.raises(ValueError):
        motor.dry_run(_f("quarentena_tabela", "tabela", "cat.s.x'; DROP TABLE y; --", check="C08"), {}, PESSOA)


def test_predictive_optimization_ponta_a_ponta(env):
    ws, _, motor = env
    ch = motor.dry_run(_f("predictive_optimization", "schema", "cat.po", check="C12"), {}, PESSOA)
    assert ch["diff"] == [{"campo": "enable_predictive_optimization", "antes": "DISABLE", "depois": "ENABLE"}]
    assert ch["risco"] == "medio" and any("VACUUM" in i["pt-BR"] and "apaga de vez" in i["pt-BR"] for i in ch["impacto"])
    ch = motor.confirmar(ch["change_id"], PESSOA)
    assert ch["estado"] == "aguardando_aprovacao", "risco médio: aprovação obrigatória"
    ch = motor.aprovar(ch["change_id"], OUTRA, {"aprovador"})
    assert ch["estado"] == "aplicada" and ws.schemas["cat.po"]["enable_predictive_optimization"] == "ENABLE"
    motor.reverter(ch["change_id"], PESSOA)
    assert ws.schemas["cat.po"]["enable_predictive_optimization"] == "DISABLE"


def test_pausar_job_com_dependentes_exige_aceite(env):
    ws, _, motor = env
    ws.jobs["600"] = {"job_id": 600, "settings": {"name": "orquestrador", "tags": {}, "tasks": [
        {"task_key": "chama", "run_job_task": {"job_id": 501}}]}}
    with pytest.raises(ValueError, match="dependências"):
        motor.dry_run(f_job(), {}, PESSOA)
    ch = motor.dry_run(f_job(), {"aceito_dependentes": True}, PESSOA)
    assert ch["estado"] == "proposta"
    assert any("orquestrador" in i["pt-BR"] for i in ch["impacto"])


def test_regra_de_duas_pessoas(env, cfg):
    ws, store, _ = env
    c = copy.deepcopy(cfg)
    c["aprovacao"]["duas_pessoas_riscos"] = ["baixo", "medio", "alto"]
    m = actions.Motor(c, store, ws.read, FakeExecutor(ws), HUB)
    ch = m.dry_run(f_cluster(), {}, PESSOA)
    ch = m.confirmar(ch["change_id"], PESSOA)
    assert ch["estado"] == "aguardando_aprovacao" and ws.writes == []
    with pytest.raises(PermissionError):
        m.aprovar(ch["change_id"], PESSOA, {"usuario", "aprovador"})
    with pytest.raises(PermissionError):
        m.aprovar(ch["change_id"], OUTRA, {"usuario"})
    ch = m.aprovar(ch["change_id"], OUTRA, {"usuario", "aprovador"})
    assert ch["estado"] == "aplicada"
    assert ch["solicitante"]["email"] == PESSOA["email"] and ch["aprovador"]["email"] == OUTRA["email"]


def test_numero_de_mudanca_obrigatorio(env, cfg):
    ws, store, _ = env
    c = copy.deepcopy(cfg)
    c["aprovacao"]["exigir_numero_mudanca"] = True
    m = actions.Motor(c, store, ws.read, FakeExecutor(ws), HUB)
    ch = m.dry_run(f_cluster(), {}, PESSOA)
    with pytest.raises(ValueError):
        m.confirmar(ch["change_id"], PESSOA)
    assert m.confirmar(ch["change_id"], PESSOA, "CHG-123")["numero_mudanca"] == "CHG-123"


def test_so_quem_pediu_confirma(env):
    _, _, motor = env
    ch = motor.dry_run(f_cluster(), {}, PESSOA)
    with pytest.raises(PermissionError):
        motor.confirmar(ch["change_id"], OUTRA)


def test_producao_sem_executor_no_workspace(env, cfg):
    ws, store, _ = env
    c = copy.deepcopy(cfg)
    c["modo"] = "producao"
    m = actions.Motor(c, store, ws.read, FakeExecutor(ws, hosts=()), HUB)
    d = m.disponibilidade(f_cluster())
    assert not d["automatico"] and any(x["k"] == "executor" for x in d["motivos"])


def test_producao_nao_exige_tag_demo(env, cfg):
    ws, store, _ = env
    c = copy.deepcopy(cfg)
    c["modo"] = "producao"
    m = actions.Motor(c, store, ws.read, FakeExecutor(ws), HUB)
    ch = m.confirmar(m.dry_run(f_cluster("de-outra-pessoa"), {}, PESSOA)["change_id"], PESSOA)
    assert ch["estado"] == "aplicada"


def test_falha_na_auditoria_impede_execucao(env, cfg):
    ws, _, _ = env

    class StoreQuebrado(MemoryStore):
        def _persist_audit(self, ev):
            if ev["evento"] == "aprovada":
                raise DatabricksError(500, "Delta indisponível")

    st = StoreQuebrado()
    m = actions.Motor(cfg, st, ws.read, FakeExecutor(ws), HUB)
    ch = m.dry_run(f_cluster(), {}, PESSOA)
    with pytest.raises(DatabricksError):
        m.confirmar(ch["change_id"], PESSOA)
    assert ws.writes == []


def test_falha_na_api_registra_falhou(env):
    ws, store, motor = env

    def quebra(*a, **k):
        raise DatabricksError(403, "PERMISSION_DENIED")

    motor.executor.api = quebra
    ch = motor.confirmar(motor.dry_run(f_cluster(), {}, PESSOA)["change_id"], PESSOA)
    assert ch["estado"] == "falhou" and "PERMISSION_DENIED" in ch["resultado"]["pt-BR"]
    assert eventos(store)[-1] == "falhou"


def test_aplicar_tag_valida_lista(env):
    ws, _, motor = env
    f = {**f_job(), "acao": {"tipo": "aplicar_tag", "params": {"chave": "area", "valores_permitidos": ["vendas"]}}}
    with pytest.raises(ValueError):
        motor.dry_run(f, {"valor": "xpto"}, PESSOA)
    ch = motor.confirmar(motor.dry_run(f, {"valor": "vendas"}, PESSOA)["change_id"], PESSOA)
    assert ch["estado"] == "aplicada"
    assert ws.jobs["501"]["settings"]["tags"] == {"les_demo": "true", "area": "vendas"}
    assert motor.reverter(ch["change_id"], PESSOA)["estado"] == "revertida"
    assert ws.jobs["501"]["settings"]["tags"] == {"les_demo": "true"}, "reversão remove a tag (API mescla tags)"
    assert ws.jobs["501"]["settings"]["schedule"]["pause_status"] == "UNPAUSED", "reset preserva o resto"


def test_hora_da_leitura_vai_para_o_fuso_do_job():
    import datetime as dt
    from actions import cron_cadencia, hora_no_fuso
    dia = dt.date(2026, 12, 4)
    assert hora_no_fuso(9, "America/Sao_Paulo", "UTC", dia) == 12, "9h em São Paulo é 12h UTC"
    assert hora_no_fuso(9, "America/Sao_Paulo", "America/Sao_Paulo", dia) == 9
    assert hora_no_fuso(9, "Fuso/Inexistente", "UTC", dia) == 9
    # Diária uma hora antes da primeira leitura (9h SP): job em UTC roda às 11h UTC, não às 8h UTC.
    assert cron_cadencia(1440, "0 0/5 * * * ?", hora_no_fuso(9, "America/Sao_Paulo", "UTC", dia)) == "0 0 11 * * ?"


# ------------------------------------------------------------------ revisão do SSA (L6, L7, L11)

def test_aplicar_tag_em_cluster_ligado_pede_aceite_de_reinicio(env):
    ws, _, motor = env
    ws.clusters["demo-ap"]["state"] = "RUNNING"
    f = {**f_cluster(), "acao": {"tipo": "aplicar_tag", "params": {"chave": "area", "valores_permitidos": ["vendas"]}}}
    ch = motor.dry_run(f, {"valor": "vendas"}, PESSOA)
    assert ch["reinicia"]
    with pytest.raises(ValueError, match="reinício"):
        motor.confirmar(ch["change_id"], PESSOA)
    assert ws.writes == []


def test_cluster_que_ligou_depois_do_dry_run_bloqueia(env):
    ws, _, motor = env
    ch = motor.dry_run(f_cluster(), {}, PESSOA)
    assert not ch["reinicia"]
    ws.clusters["demo-ap"]["state"] = "RUNNING"
    ch = motor.confirmar(ch["change_id"], PESSOA)
    assert ch["estado"] == "bloqueada" and ch["bloqueios"][0]["k"] == "ligou" and ws.writes == []


def test_desligar_o_automatico_corta_propostas_ja_feitas(env, cfg):
    ws, _, motor = env
    ch = motor.dry_run(f_cluster(), {}, PESSOA)
    cfg["modo_automatico"]["global"] = "desligado"
    with pytest.raises(actions.Blocked) as e:
        motor.confirmar(ch["change_id"], PESSOA)
    assert e.value.motivos[0]["k"] == "automatico_desligado" and ws.writes == []


def test_proposta_vence(env):
    ws, store, motor = env
    ch = motor.dry_run(f_cluster(), {}, PESSOA)
    velho = store.get_change(ch["change_id"])
    velho["criado_em"] = "2026-01-01T00:00:00+00:00"
    store.changes[ch["change_id"]] = velho
    with pytest.raises(actions.Blocked) as e:
        motor.confirmar(ch["change_id"], PESSOA)
    assert e.value.motivos[0]["k"] == "expirada" and ws.writes == []


def test_jobs_get_le_todas_as_paginas():
    tasks = [{"task_key": f"t{i}"} for i in range(150)]

    def api(host, method, path, params=None, **kw):
        if params.get("page_token") == "p2":
            return {"settings": {"tasks": tasks[100:]}}
        return {"job_id": 1, "settings": {"name": "grande", "tasks": tasks[:100]}, "next_page_token": "p2"}

    j = actions.jobs_get(api, "h", 1)
    assert len(j["settings"]["tasks"]) == 150 and "next_page_token" not in j



# ------------------------------------------------------------------ revisão do SSA (AC6 a AC10)

def test_reversao_so_por_envolvidos_e_sem_deriva(env):
    ws, _, motor = env
    ch = motor.confirmar(motor.dry_run(f_cluster(), {}, PESSOA)["change_id"], PESSOA)
    assert ch["estado"] == "aplicada"
    with pytest.raises(PermissionError):
        motor.reverter(ch["change_id"], {"email": "outro@x", "id": "u9"}, {"usuario"})
    ws.clusters["demo-ap"]["autotermination_minutes"] = 45  # o dono mudou depois
    r = motor.reverter(ch["change_id"], OUTRA, {"aprovador"})
    assert r["estado"] == "aplicada", "a reversão foi bloqueada pela deriva"
    assert ws.clusters["demo-ap"]["autotermination_minutes"] == 45, "não apaga a mudança do dono"


def test_falha_depois_de_escrever_pode_reverter(env, monkeypatch):
    ws, _, motor = env
    ch = motor.dry_run(f_cluster(), {}, PESSOA)
    acao = actions.CATALOGO["definir_auto_termination"]
    monkeypatch.setattr(type(acao), "conferir", lambda self, e, d: False)  # releitura não confirma
    ch = motor.confirmar(ch["change_id"], PESSOA)
    assert ch["estado"] == "falhou" and ch["escrita_tentada"]
    monkeypatch.undo()
    r = motor.reverter(ch["change_id"], PESSOA, {"usuario"})
    assert r["estado"] == "revertida" and ws.clusters["demo-ap"]["autotermination_minutes"] == 0


def test_valores_que_pioram_o_custo_e_tag_sem_lista(env):
    ws, _, motor = env
    ws.clusters["demo-ap"]["autotermination_minutes"] = 30
    with pytest.raises(ValueError, match="menor que o atual"):
        motor.dry_run(f_cluster(), {"minutos": 60}, PESSOA)
    f = {**f_job(), "acao": {"tipo": "aplicar_tag", "params": {"chave": "area", "valores_permitidos": []}}}
    with pytest.raises(ValueError, match="valores permitidos"):
        motor.dry_run(f, {"valor": "qualquer"}, PESSOA)


def test_pausar_job_sem_leitura_das_execucoes_bloqueia(env, monkeypatch):
    ws, _, motor = env
    original = ws.read

    def sem_runs(host, method, path, **kw):
        if path == "/api/2.2/jobs/runs/list":
            raise DatabricksError(503, "indisponível")
        return original(host, method, path, **kw)

    motor.read = sem_runs
    ch = motor.dry_run(f_job(), {"aceito_dependentes": True}, PESSOA)
    assert ch["estado"] == "bloqueada" and any(b["k"] == "sem_execucoes" for b in ch["bloqueios"])


def test_producao_nao_altera_cluster_ligado(env, cfg):
    ws, _, motor = env
    cfg["modo"] = "producao"
    ws.clusters["de-outra-pessoa"]["state"] = "RUNNING"
    ch = motor.dry_run(f_cluster("de-outra-pessoa"), {}, PESSOA)
    assert ch["estado"] == "bloqueada" and any(b["k"] == "cluster_ligado" for b in ch["bloqueios"])


def test_predictive_optimization_herdada_bloqueia(env):
    ws, _, motor = env
    ws.schemas["cat.po"]["enable_predictive_optimization"] = "INHERIT"
    original = ws.read

    def herdada(host, method, path, **kw):
        r = original(host, method, path, **kw)
        if path.startswith("/api/2.1/unity-catalog/schemas/"):
            r = {**r, "effective_predictive_optimization_flag": {"value": "ENABLE"}}
        return r

    motor.read = herdada
    ch = motor.dry_run(_f("predictive_optimization", "schema", "cat.po", check="C12"), {}, PESSOA)
    assert ch["estado"] == "bloqueada" and ch["bloqueios"][0]["k"] == "ja_efetivo"
