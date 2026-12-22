"""Ações de risco médio (24/11): migrar job de all-purpose para job compute e
ligar Photon. Dry-run com diff, aprovação obrigatória, execução por jobs/reset, reversão e travas.
Também a camada ao vivo: achados de configuração e "Resolvido" no re-scan."""

import copy

import pytest

import actions
import adapters
import live
from conftest import HUB
from rules import checks
from rules.engine import Ctx
from store import MemoryStore
from test_actions import PESSOA, OUTRA, FakeExecutor, FakeWorkspace

CLUSTER_AP = {"cluster_id": "ap-1", "cluster_name": "les-demo-ap-job", "cluster_source": "UI", "state": "TERMINATED",
              "spark_version": "15.4.x-scala2.12", "node_type_id": "m5d.large", "driver_node_type_id": "m5d.large",
              "num_workers": 1, "spark_conf": {"spark.sql.shuffle.partitions": "64"}, "custom_tags": {"les_demo": "true"},
              "policy_id": "POL1", "data_security_mode": "USER_ISOLATION", "runtime_engine": "STANDARD",
              "autotermination_minutes": 120, "single_user_name": "x@y", "aws_attributes": {"availability": "ON_DEMAND"}}


class WS(FakeWorkspace):
    def __init__(self):
        super().__init__()
        self.clusters["ap-1"] = copy.deepcopy(CLUSTER_AP)
        self.jobs["700"] = {"job_id": 700, "creator_user_name": "ana@x", "settings": {
            "name": "les-demo-job-ap", "tags": {"les_demo": "true"}, "run_as": {"user_name": "ana@x"},
            "schedule": {"quartz_cron_expression": "0 0 0/2 * * ?", "timezone_id": "UTC", "pause_status": "UNPAUSED"},
            "tasks": [{"task_key": "carga", "existing_cluster_id": "ap-1", "notebook_task": {"notebook_path": "/x"}},
                      {"task_key": "agrega", "existing_cluster_id": "ap-1", "depends_on": [{"task_key": "carga"}],
                       "notebook_task": {"notebook_path": "/y"}}]}}
        self.jobs["800"] = {"job_id": 800, "creator_user_name": "ana@x", "settings": {
            "name": "les-demo-job-pesado", "tags": {"les_demo": "true"},
            "job_clusters": [{"job_cluster_key": "main", "new_cluster": {
                "spark_version": "15.4.x-scala2.12", "node_type_id": "m5d.large", "num_workers": 2, "runtime_engine": "STANDARD"}}],
            "tasks": [{"task_key": "pesado", "job_cluster_key": "main", "notebook_task": {"notebook_path": "/z"}}]}}
        self.libs = {"ap-1": [{"pypi": {"package": "faker==24.0"}}]}

    def read(self, host, method, path, **kw):
        p = kw.get("params", {})
        if path == "/api/2.0/libraries/cluster-status":
            return {"library_statuses": [{"library": lib, "status": "INSTALLED"} for lib in self.libs.get(p["cluster_id"], [])]}
        if path == "/api/2.0/sql/warehouses":
            return {"warehouses": [{"id": "wh-1", "name": "les-demo-wh", "auto_stop_mins": 5,
                                    "tags": {"custom_tags": [{"key": "les_demo", "value": "true"}]}}]}
        if path == "/api/2.1/clusters/list-node-types":
            return {"node_types": [{"node_type_id": "m5d.large", "num_cores": 2, "photon_worker_capable": True, "photon_driver_capable": True},
                                   {"node_type_id": "t3.small", "num_cores": 2}]}
        if path == "/api/2.1/clusters/list":
            return {"clusters": list(copy.deepcopy(self.clusters).values())}
        if path == "/api/2.2/jobs/list":
            return {"jobs": [copy.deepcopy(j) for j in self.jobs.values()]}
        if path == "/api/2.2/jobs/runs/list":
            return {"runs": [{"run_id": 1, "state": {"result_state": "SUCCESS"}, "execution_duration": 12 * 60000}] * 3}
        return super().read(host, method, path, **kw)


def fjob(jid, tipo, **extra):
    return {"id": f"f-{jid}-{tipo}", "check_id": "C02" if tipo == "migrar_job_compute" else "C16", "workspace_id": "1",
            "workspace_nome": "hub", "workspace_url": HUB, "objeto_tipo": "job", "objeto_id": jid, "objeto_nome": jid,
            "titulo": {"pt-BR": "t", "en": "t"}, "acao": {"tipo": tipo, "params": {}}, "travas": [], "origem": "real",
            "extra": {"les_demo": True, "fator": 2.9, "equilibrio": 0.655, **extra}}


@pytest.fixture
def env(cfg):
    ws = WS()
    store = MemoryStore()
    return ws, store, actions.Motor(cfg, store, ws.read, FakeExecutor(ws), HUB)


def resets(ws):
    return [w for w in ws.writes if w[1] == "/api/2.2/jobs/reset"]


# ------------------------------------------------------------------ migrar para job compute

def test_migrar_dry_run_aprovacao_aplicacao_e_reversao(env):
    ws, store, motor = env
    antes = copy.deepcopy(ws.jobs["700"]["settings"])
    ch = motor.dry_run(fjob("700", "migrar_job_compute"), {}, PESSOA)
    assert ch["estado"] == "proposta" and ch["risco"] == "medio" and ch["exige_aprovacao"] and not ch["duas_pessoas"]
    campos = [d["campo"] for d in ch["diff"]]
    assert campos == ["tasks[carga].compute", "tasks[agrega].compute", "job_clusters"]
    assert ws.writes == []
    ch = motor.confirmar(ch["change_id"], PESSOA)
    assert ch["estado"] == "aguardando_aprovacao" and ws.writes == [], "risco médio: aprovação obrigatória antes de executar"
    with pytest.raises(PermissionError):
        motor.aprovar(ch["change_id"], PESSOA, {"usuario"})
    ch = motor.aprovar(ch["change_id"], PESSOA, {"usuario", "aprovador"})
    assert ch["estado"] == "aplicada", ch["resultado"]
    s = ws.jobs["700"]["settings"]
    assert all("existing_cluster_id" not in t and t["job_cluster_key"] == "les_job_ap_1" for t in s["tasks"])
    spec = s["job_clusters"][0]["new_cluster"]
    for k in ("spark_version", "node_type_id", "driver_node_type_id", "num_workers", "spark_conf", "policy_id",
              "data_security_mode", "runtime_engine", "aws_attributes"):
        assert spec[k] == CLUSTER_AP[k], k
    assert spec["custom_tags"] == {"les_demo": "true"} and "single_user_name" not in spec
    assert "autotermination_minutes" not in spec
    assert s["tasks"][0]["libraries"] == [{"pypi": {"package": "faker==24.0"}}], "bibliotecas do cluster vão para as tarefas"
    assert s["tasks"][1]["depends_on"] == [{"task_key": "carga"}], "dependências preservadas"
    assert "run_as" not in resets(ws)[0][3]["new_settings"], "run_as fica de fora do reset"
    ch = motor.reverter(ch["change_id"], PESSOA)
    assert ch["estado"] == "revertida"
    restaurado = ws.jobs["700"]["settings"]
    assert [t.get("existing_cluster_id") for t in restaurado["tasks"]] == ["ap-1", "ap-1"]
    assert "job_clusters" not in restaurado or not restaurado["job_clusters"]
    assert restaurado["schedule"] == antes["schedule"]


def test_migrar_travas(env, cfg):
    ws, store, motor = env
    ws.jobs["700"]["settings"]["deployment"] = {"kind": "BUNDLE"}
    ch = motor.dry_run(fjob("700", "migrar_job_compute"), {}, PESSOA)
    assert ch["estado"] == "bloqueada" and ch["bloqueios"][0]["k"] == "bundle"
    ws.jobs["700"]["settings"].pop("deployment")
    ws.jobs["700"]["settings"]["tags"] = {}
    ch = motor.dry_run(fjob("700", "migrar_job_compute"), {}, PESSOA)
    assert ch["estado"] == "bloqueada" and any(b["k"] == "demo_tag" for b in ch["bloqueios"])
    ch = motor.dry_run(fjob("800", "migrar_job_compute"), {}, PESSOA)
    assert any(b["k"] == "sem_cluster_existente" for b in ch["bloqueios"])
    assert ws.writes == []


def test_achado_real_fora_do_demo_so_passo_a_passo(env):
    _, _, motor = env
    f = fjob("700", "migrar_job_compute")
    f["extra"]["les_demo"] = False
    d = motor.disponibilidade(f)
    assert d["passo_a_passo"] and not d["automatico"] and any(m["k"] == "real_fora_demo" for m in d["motivos"])


def test_duas_pessoas_no_risco_medio_quando_configurado(env, cfg):
    ws, store, _ = env
    c = copy.deepcopy(cfg)
    c["aprovacao"]["duas_pessoas_riscos"] = ["medio", "alto"]
    m = actions.Motor(c, store, ws.read, FakeExecutor(ws), HUB)
    ch = m.confirmar(m.dry_run(fjob("700", "migrar_job_compute"), {}, PESSOA)["change_id"], PESSOA)
    with pytest.raises(PermissionError):
        m.aprovar(ch["change_id"], PESSOA, {"usuario", "aprovador"})
    assert m.aprovar(ch["change_id"], OUTRA, {"usuario", "aprovador"})["estado"] == "aplicada"


# ------------------------------------------------------------------ Photon

def test_photon_liga_e_reverte(env):
    ws, store, motor = env
    ch = motor.dry_run(fjob("800", "ligar_photon"), {}, PESSOA)
    assert ch["diff"] == [{"campo": "main.runtime_engine", "antes": "STANDARD", "depois": "PHOTON"}]
    assert any("2.9x" in i["pt-BR"] for i in ch["impacto"]), "impacto mostra o custo maior do DBU"
    ch = motor.aprovar(motor.confirmar(ch["change_id"], PESSOA)["change_id"], PESSOA, {"aprovador"})
    assert ch["estado"] == "aplicada"
    assert ws.jobs["800"]["settings"]["job_clusters"][0]["new_cluster"]["runtime_engine"] == "PHOTON"
    motor.reverter(ch["change_id"], PESSOA)
    assert ws.jobs["800"]["settings"]["job_clusters"][0]["new_cluster"]["runtime_engine"] == "STANDARD"


def test_photon_travas(env):
    ws, _, motor = env
    ws.jobs["800"]["settings"]["job_clusters"][0]["new_cluster"]["node_type_id"] = "t3.small"
    ch = motor.dry_run(fjob("800", "ligar_photon"), {}, PESSOA)
    assert any(b["k"] == "no_sem_photon" for b in ch["bloqueios"])
    ws.jobs["800"]["settings"]["job_clusters"][0]["new_cluster"].update(node_type_id="m5d.large", runtime_engine="PHOTON")
    ch = motor.dry_run(fjob("800", "ligar_photon"), {}, PESSOA)
    assert any(b["k"] == "ja_photon" for b in ch["bloqueios"])
    ch = motor.dry_run(fjob("700", "ligar_photon"), {}, PESSOA)
    assert any(b["k"] == "sem_job_compute" for b in ch["bloqueios"])


def test_estimativa_photon_e_honesta():
    est = checks.estimativa_photon(100.0, 0.0, 2.9, [0.3, 0.5, 0.7])
    assert est["equilibrio"] == pytest.approx(1 - 1 / 2.9)
    eco = {c["reducao"]: c["economia"] for c in est["cenarios"]}
    assert eco[0.3] < 0 and eco[0.5] < 0 and eco[0.7] > 0, "só compensa acima do ponto de equilíbrio"
    com_vm = checks.estimativa_photon(100.0, 100.0, 2.9, [0.5])
    assert com_vm["equilibrio"] < est["equilibrio"], "VM cai junto com o tempo e antecipa o equilíbrio"


# ------------------------------------------------------------------ camada ao vivo e re-scan

def ctx_real(cfg, th):
    c = Ctx(cfg, th, adapters.para("aws"), {"1": {"workspace_name": "hub", "workspace_url": HUB}}, 30, "real")
    c.precos = {"PREMIUM_ALL_PURPOSE_COMPUTE": 0.55, "PREMIUM_JOBS_COMPUTE": 0.15}
    return c


def test_execucoes_por_dia():
    assert live.execucoes_por_dia({"quartz_cron_expression": "0 0 0/2 * * ?"}) == 12
    assert live.execucoes_por_dia({"quartz_cron_expression": "0 0/30 * * * ?"}) == 48
    assert live.execucoes_por_dia({"quartz_cron_expression": "0 15 3 * * ?"}) == 1
    assert live.execucoes_por_dia(None) is None


def test_ao_vivo_gera_achados_de_configuracao(cfg, th):
    ws = WS()
    est = live.coletar(ws.read, HUB)
    out = {(f["check_id"], f["objeto_id"]): f for f in live.achados(est, ctx_real(cfg, th), ws.read, HUB, "1", set())}
    c02 = out[("C02", "700")]
    assert c02["acao"]["tipo"] == "migrar_job_compute" and c02["origem"] == "real" and c02["extra"]["les_demo"]
    assert c02["economia_mensal"] > 0, "auto-termination de 120 min com execução a cada 2 h mantém o all-purpose ligado"
    c16 = out[("C16", "800")]
    assert c16["acao"]["tipo"] == "ligar_photon" and c16["extra"]["fator"] == 2.9
    assert ("C03", "ap-1") in out


def test_resolvido_no_rescan(cfg, th, env):
    ws, store, motor = env
    est = live.coletar(ws.read, HUB)
    fs = live.achados(est, ctx_real(cfg, th), ws.read, HUB, "1", set())
    ch = motor.dry_run(next(f for f in fs if f["check_id"] == "C02"), {}, PESSOA)
    motor.aprovar(motor.confirmar(ch["change_id"], PESSOA)["change_id"], PESSOA, {"aprovador"})
    ws.clusters["ap-1"]["autotermination_minutes"] = 30
    est2 = live.coletar(ws.read, HUB)
    n = live.resolver(fs, est2, "1", 60)
    st = {(f["check_id"], f["objeto_id"]): f["status"] for f in fs}
    assert st[("C02", "700")] == "resolvido" and st[("C03", "ap-1")] == "resolvido" and st[("C16", "800")] == "aberto"
    assert n == 2
    assert next(f for f in fs if f["check_id"] == "C02")["estado_atual"]["existing_cluster_id"] is None


def test_tag_les_demo_vem_do_estado_atual(cfg, th):
    ws = WS()
    est = live.coletar(ws.read, HUB)
    f = {"id": "x", "check_id": "C10", "workspace_id": "1", "objeto_tipo": "job", "objeto_id": "700", "status": "aberto",
         "origem": "real", "extra": {}}
    live.resolver([f], est, "1", 60)
    assert f["extra"]["les_demo"] is True


def test_photon_com_vm_antecipa_equilibrio_no_aws(cfg, th):
    ad = adapters.para("aws")
    assert ad.preco_vm("r5d.xlarge") == 0.288 and ad.fator_dbu_photon("jobs") == 2.9
    ws = WS()
    ws.jobs["800"]["settings"]["job_clusters"][0]["new_cluster"]["node_type_id"] = "r5d.xlarge"
    est = live.coletar(ws.read, HUB)
    f = next(x for x in live.achados(est, ctx_real(cfg, th), ws.read, HUB, "1", set()) if x["check_id"] == "C16")
    assert f["extra"]["equilibrio"] < 1 - 1 / 2.9, "a VM cai junto com o tempo: o equilíbrio fica abaixo de 65%"


def test_resolvido_no_rescan_warehouse_e_uc():
    est = {"clusters": {}, "jobs": {}, "lido_em": "agora", "warehouses": {
        "wh-1": {"id": "wh-1", "auto_stop_mins": 10, "tags": {"custom_tags": [{"key": "les_demo", "value": "true"}]}}}}

    def api(host, method, path, **kw):
        if path.endswith("/tables/cat.s.t"):
            return {"comment": "[QUARENTENA 2026-11-24: ...]"}
        if path.endswith("/schemas/cat.po"):
            return {"enable_predictive_optimization": "ENABLE"}
        raise live.DatabricksError(404, "não existe")

    base = {"workspace_id": "1", "status": "aberto", "extra": {}}
    fs = [{**base, "id": "a", "check_id": "C05", "objeto_tipo": "warehouse", "objeto_id": "wh-1", "acao": {"tipo": "auto_stop_warehouse"}},
          {**base, "id": "b", "check_id": "C08", "objeto_tipo": "tabela", "objeto_id": "cat.s.t", "origem": "real"},
          {**base, "id": "c", "check_id": "C12", "objeto_tipo": "schema", "objeto_id": "cat.po", "origem": "real"},
          {**base, "id": "d", "check_id": "C08", "objeto_tipo": "tabela", "objeto_id": "cat.s.sintetica", "origem": "sintetico"}]
    n = live.resolver(fs, est, "1", 60, api=api, host="h", uc_tags=lambda nome, tipo: {"les_demo": "true"}, limite_c05=10)
    assert n == 3 and [f["status"] for f in fs] == ["resolvido", "resolvido", "resolvido", "aberto"]
    assert all(f["extra"].get("les_demo") for f in fs[:3])
