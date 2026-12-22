"""
Recursos reais e baratos do demo, para os dois modos de correção funcionarem de verdade
(design, seção 5A.5). Tudo leva a tag les_demo=true; o modo automático, em demo, só age
sobre objetos com essa tag.

- cluster all-purpose single node, sem auto-termination, criado e desligado em seguida;
- job serverless mínimo, agendado a cada 6 horas, que falha de propósito.

Idempotente: reaproveita os recursos pelo nome e grava os IDs em demo/estado_demo.json.
Uso: python demo/recursos_reais.py --profile <perfil> [--disparar-falhas 5]
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "install"))

from comum import client, load_cfg, ok, warn  # noqa: E402

TAGS = {"les_demo": "true", "app": "lakehouse-efficiency-studio"}
CLUSTER_NAME = "les-demo-ap-sem-autoterminacao"
JOB_NAME = "les-demo-job-falha-proposital"
NOTEBOOK = "# Databricks notebook source\n# Job de demonstração do Lakehouse Efficiency Studio: falha de propósito.\n" \
           "raise RuntimeError('Falha proposital do demo do Lakehouse Efficiency Studio (fonte indisponível).')\n"


def menor_no(w) -> str:
    tipos = w.api_client.do("GET", "/api/2.1/clusters/list-node-types")["node_types"]
    # Com disco local: dispensa configurar volume extra (alguns provedores exigem).
    bons = [t for t in tipos if not t.get("is_deprecated") and not t.get("is_hidden") and t.get("num_gpus", 0) == 0
            and t.get("memory_mb", 0) >= 8000 and (t.get("node_instance_type") or {}).get("local_disks", 0) > 0
            and "graviton" not in str(t.get("category", "")).lower() and not t["node_type_id"].split(".")[0].endswith("g")
            and not t["node_type_id"].split(".")[0][:-1].endswith("g")]
    return min(bons or tipos, key=lambda t: (t.get("num_cores", 99), t.get("memory_mb", 1e9)))["node_type_id"]


def lts(w) -> str:
    vs = w.api_client.do("GET", "/api/2.1/clusters/spark-versions")["versions"]
    cand = sorted([v["key"] for v in vs if "LTS" in v["name"] and "ml" not in v["key"] and "photon" not in v["key"]
                   and "aarch64" not in v["key"]], reverse=True)
    return cand[0]


def cluster(w, me: str) -> str:
    for c in w.api_client.do("GET", "/api/2.1/clusters/list").get("clusters", []):
        if c["cluster_name"] == CLUSTER_NAME and (c.get("custom_tags") or {}).get("les_demo") == "true":
            ok(f"cluster do demo já existe: {c['cluster_id']}")
            if c.get("data_security_mode") != "USER_ISOLATION":
                # Cluster dedicado a uma pessoa só pode ser editado por admin; o executor não é admin.
                w.api_client.do("POST", "/api/2.1/clusters/update", body={
                    "cluster_id": c["cluster_id"], "update_mask": "data_security_mode,single_user_name",
                    "cluster": {"data_security_mode": "USER_ISOLATION", "single_user_name": None}})
                ok("modo de acesso ajustado para USER_ISOLATION (padrão, editável pelo executor com CAN_MANAGE)")
            return c["cluster_id"]
    body = {"cluster_name": CLUSTER_NAME, "spark_version": lts(w), "node_type_id": menor_no(w), "num_workers": 0,
            "autotermination_minutes": 0, "data_security_mode": "USER_ISOLATION",
            "spark_conf": {"spark.databricks.cluster.profile": "singleNode", "spark.master": "local[*]"},
            "custom_tags": {**TAGS, "ResourceClass": "SingleNode"}}
    cid = w.api_client.do("POST", "/api/2.1/clusters/create", body=body)["cluster_id"]
    ok(f"cluster criado: {cid} ({body['node_type_id']}, {body['spark_version']}, sem auto-termination)")
    time.sleep(5)
    w.api_client.do("POST", "/api/2.1/clusters/delete", body={"cluster_id": cid})
    ok("cluster desligado em seguida (fica TERMINATED; o demo nunca precisa ligá-lo)")
    return cid


def job(w, me: str) -> str:
    pasta = f"/Users/{me}/lakehouse-efficiency-studio-demo"
    w.workspace.mkdirs(pasta)
    w.api_client.do("POST", "/api/2.0/workspace/import", body={
        "path": f"{pasta}/falha_proposital", "format": "SOURCE", "language": "PYTHON", "overwrite": True,
        "content": base64.b64encode(NOTEBOOK.encode()).decode()})
    for j in w.api_client.do("GET", "/api/2.2/jobs/list", query={"name": JOB_NAME}).get("jobs", []):
        if (j["settings"].get("tags") or {}).get("les_demo") == "true":
            ok(f"job do demo já existe: {j['job_id']}")
            return str(j["job_id"])
    body = {"name": JOB_NAME, "tags": TAGS, "max_concurrent_runs": 1,
            "description": "Job de demonstração do Lakehouse Efficiency Studio. Falha de propósito; sem dado real.",
            "schedule": {"quartz_cron_expression": "0 0 0/6 * * ?", "timezone_id": "America/Sao_Paulo", "pause_status": "UNPAUSED"},
            "tasks": [{"task_key": "falha", "notebook_task": {"notebook_path": f"{pasta}/falha_proposital"}}]}
    jid = w.api_client.do("POST", "/api/2.2/jobs/create", body=body)["job_id"]
    ok(f"job serverless criado: {jid} (a cada 6 h, falha de propósito)")
    return str(jid)


WH_NAME = "les-demo-wh-auto-stop"


def warehouse(w) -> str:
    for x in w.api_client.do("GET", "/api/2.0/sql/warehouses").get("warehouses", []):
        tags = {t["key"]: t["value"] for t in (x.get("tags") or {}).get("custom_tags", [])}
        if x["name"] == WH_NAME and tags.get("les_demo") == "true":
            ok(f"warehouse do demo já existe: {x['id']}")
            return x["id"]
    wid = w.api_client.do("POST", "/api/2.0/sql/warehouses", body={
        "name": WH_NAME, "cluster_size": "2X-Small", "min_num_clusters": 1, "max_num_clusters": 1, "auto_stop_mins": 60,
        "enable_serverless_compute": True, "warehouse_type": "PRO",
        "tags": {"custom_tags": [{"key": k, "value": v} for k, v in TAGS.items()]}})["id"]
    w.api_client.do("POST", f"/api/2.0/sql/warehouses/{wid}/stop")
    ok(f"warehouse serverless 2X-Small criado e parado: {wid} (auto-stop 60 min)")
    return wid


def uc(w, cfg) -> dict:
    """Tabela para a quarentena e schema para a predictive optimization, ambos com a tag les_demo."""
    from comum import Sql
    sql = Sql(w, cfg["warehouse_id"])
    cat, sint = cfg["catalogo_app"], cfg["schema_sintetico"]
    tabela = f"{cat}.{sint}.les_demo_tabela_nao_lida"
    sql(f"CREATE TABLE IF NOT EXISTS {tabela} AS SELECT id, id * 2 AS valor FROM range(1000)")
    sql(f"ALTER TABLE {tabela} SET TAGS ('les_demo' = 'true')")
    sql(f"COMMENT ON TABLE {tabela} IS 'Tabela do demo do Lakehouse Efficiency Studio: escrita e nunca lida.'")
    schema = f"{cat}.les_demo_po"
    sql(f"CREATE SCHEMA IF NOT EXISTS {schema} COMMENT 'Demo do Lakehouse Efficiency Studio: schema sem predictive optimization'")
    sql(f"ALTER SCHEMA {schema} SET TAGS ('les_demo' = 'true')")
    sql(f"ALTER SCHEMA {schema} DISABLE PREDICTIVE OPTIMIZATION")
    sql(f"CREATE TABLE IF NOT EXISTS {schema}.vendas_demo AS SELECT id, id % 100 AS loja FROM range(5000)")
    ok(f"UC: {tabela} (tag les_demo) e {schema} (PO desligada, tag les_demo)")
    return {"tabela_quarentena": tabela, "schema_po": schema}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile")
    ap.add_argument("--disparar-falhas", type=int, default=0, help="dispara N execuções agora para ter histórico real")
    a = ap.parse_args()
    cfg = load_cfg()
    if cfg["modo"] != "demo":
        warn("recursos de demo só existem em modo demo")
        return 1
    w = client(a.profile)
    me = w.current_user.me().user_name
    estado = {"cluster_id": cluster(w, me), "job_id": job(w, me), "warehouse_id": warehouse(w), **uc(w, cfg),
              "workspace_id": str(w.get_workspace_id()), "workspace_url": w.config.host.rstrip("/")}
    for _ in range(a.disparar_falhas):
        w.api_client.do("POST", "/api/2.2/jobs/run-now", body={"job_id": int(estado["job_id"])})
        time.sleep(1)
    with open(os.path.join(ROOT, "demo", "estado_demo.json"), "w", encoding="utf-8") as f:
        json.dump(estado, f, indent=1)
    ok(f"demo/estado_demo.json: {estado}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
