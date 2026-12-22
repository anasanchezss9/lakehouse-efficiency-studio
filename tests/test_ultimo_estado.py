"""Último estado do objeto, não só o histórico: job com execução em andamento (a timeline só grava o resultado quando a
execução termina), cluster que já não roda job nenhum (migrado) e job ou cluster apagado, conferidos pela API."""

import datetime as dt

import live
from core import DatabricksError
from rules import checks
from test_rules import _c14_row, ctx


def test_c14_streaming_rodando_nao_vira_falha(cfg, th):
    rows = {"c14_jobs_falhando.sql": [
        # Caso visto num piloto: contínuo, últimas terminadas canceladas, a sexta execução rodando há dias.
        _c14_row(job_id="elk", trigger_type=None, execucoes=5, ultimo_resultado="CANCELLED", ultimo_codigo="USER_CANCELED",
                 ultima_execucao="2026-11-07T16:57:00", rodando_ate="2026-12-02T09:00:00", run_em_andamento="4950543"),
        # Agendado, com falhas no histórico, rodando agora: fica, mas sem pausar e sem economia.
        _c14_row(job_id="cron", ultima_execucao="2026-12-01T03:00:00", rodando_ate="2026-12-02T03:40:00", run_em_andamento="77"),
        # Execução "em andamento" antiga, anterior à última terminada: não conta.
        _c14_row(job_id="velho", ultima_execucao="2026-12-01T03:00:00", rodando_ate="2026-11-30T03:00:00"),
    ]}
    out = {f["objeto_id"]: f for f in checks.C14().evaluate(ctx(cfg, th), rows)}
    assert "elk" not in out
    c = out["cron"]
    assert c["acao"] is None and c["economia_mensal"] == 0 and "em execução agora" in c["titulo"]["pt-BR"]
    assert any(t["k"] == "em_execucao" for t in c["travas"]) and c["extra"]["em_execucao"] == "77"
    assert next(e["v"] for e in c["evidencia"] if e["k"] == "ultimo_resultado") == "RUNNING"
    assert out["velho"]["acao"]["tipo"] == "pausar_job"


def _c02(**kw):
    r = {"workspace_id": "111", "cluster_id": "k1", "cluster_name": "cluster-std-onenumber", "owned_by": "x", "jobs_distintos": 3,
         "execucoes_jobs": 9, "execucoes_externas": 0, "dags_externos": 0, "horas_jobs": 300, "horas_externas": 0,
         "exemplos_jobs": ["1"], "exemplos_dags": [], "horas_ligado": 720, "dias_observados": 84, "custo_cluster_usd": 10000}
    r.update(kw)
    return r


def test_c02_cluster_sem_job_ha_dias_entra_como_resolvido(cfg, th):
    hoje = dt.date.today()
    rows = {"c02_producao_all_purpose.sql": [
        _c02(cluster_id="migrado", ultima_tarefa=f"{hoje - dt.timedelta(days=14)}T10:00:00"),
        _c02(cluster_id="ativo", ultima_tarefa=f"{hoje - dt.timedelta(days=1)}T10:00:00"),
        _c02(cluster_id="sem_data")]}
    out = {f["objeto_id"]: f for f in checks.C02().evaluate(ctx(cfg, th), rows)}
    m = out["migrado"]
    assert m["status"] == "resolvido" and m["estado_atual"]["dias_sem_job"] == 14 and m["estado_atual"]["fonte"] == "system_tables"
    assert out["ativo"]["status"] == "aberto" and out["sem_data"]["status"] == "aberto"


def test_conferir_estado_pela_api_em_qualquer_workspace():
    def api(host, method, path, params=None, **kw):
        if host == "https://sem-acesso":
            raise DatabricksError(403, "SP leitor sem acesso")
        if path.endswith("jobs/get"):
            if params["job_id"] == "apagado_job":
                raise DatabricksError(400, "INVALID_PARAMETER_VALUE: Job 9 does not exist.")
            pausa = "PAUSED" if params["job_id"] == "pausado" else "UNPAUSED"
            return {"settings": {"schedule": {"quartz_cron_expression": "0 0 * * * ?", "pause_status": pausa}}}
        if path.endswith("runs/list"):
            return {"runs": [{"run_id": 4950543, "start_time": 1}]} if params["job_id"] == "rodando" else {"runs": []}
        if params["cluster_id"] == "apagado":
            raise DatabricksError(400, "INVALID_PARAMETER_VALUE: Cluster apagado does not exist")
        return {"state": "RUNNING"}

    def f(check, tipo, oid, host="https://ws2", eco=100.0):
        return {"id": oid, "check_id": check, "objeto_tipo": tipo, "objeto_id": oid, "workspace_url": host, "origem": "real",
                "status": "aberto", "economia_mensal": eco, "acao": {"tipo": "pausar_job"}, "travas": []}

    fs = [f("C14", "job", "rodando"), f("C14", "job", "parado"), f("C02", "cluster", "apagado"), f("C03", "cluster", "vivo"),
          f("C14", "job", "outro", host="https://sem-acesso"), f("C14", "job", "pausado"), f("C14", "job", "apagado_job")]
    n = live.conferir_estado(fs, api)
    por = {x["id"]: x for x in fs}
    assert por["rodando"]["acao"] is None and por["rodando"]["economia_mensal"] == 0
    assert por["rodando"]["estado_atual"]["run_em_andamento"] == "4950543"
    assert por["parado"]["acao"] == {"tipo": "pausar_job"} and "estado_atual" not in por["parado"]
    assert por["apagado"]["status"] == "resolvido" and por["apagado"]["estado_atual"]["apagado"]
    assert por["vivo"]["status"] == "aberto" and por["outro"]["acao"] == {"tipo": "pausar_job"}
    assert por["pausado"]["status"] == "resolvido" and por["pausado"]["estado_atual"]["pause_status"] == "PAUSED"
    assert por["apagado_job"]["status"] == "resolvido" and por["apagado_job"]["estado_atual"]["apagado"]
    assert (n["em_execucao"], n["apagados"], n["pausados"], n["sem_acesso"]) == (1, 2, 1, 1)
