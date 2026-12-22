"""
Gerador de dados sintéticos por preset (design, seção 5A.5). Reproduzível: os fatos saem de
funções de hash determinísticas sobre o preset, e as datas são relativas ao dia da geração
(rode de novo para "atualizar" o demo). As tabelas têm os mesmos nomes e tipos das colunas
das system tables que as regras usam; as views da camada de fontes apontam para elas.

Uso: python demo/gerar_sintetico.py --profile <perfil> [--preset varejo-streaming-pesado]
Pré-requisito: demo/recursos_reais.py (IDs reais do cluster e do job do demo).

O mesmo gerador também monta cada tabela como CTE de uma consulta só leitura (DestinoCte), o
que permite validar regras e dados sintéticos sem criar nada no workspace
(scripts/validar_sintetico.py).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "install"))

ACCT = "les-demo-account"
# Workers preemptible com fallback é o padrão do preset; os clusters e jobs on-demand são os cenários do C43.
DISP_PADRAO = "PREEMPTIBLE_WITH_FALLBACK_GCP"
AWS_NULO = "CAST(NULL AS STRUCT<first_on_demand: BIGINT, availability: STRING>)"
AZURE_NULO = "CAST(NULL AS STRUCT<first_on_demand: BIGINT, availability: STRING, spot_bid_max_price: DOUBLE>)"
SP_ETL = "sp-etl@aurora.example"


def lit(v) -> str:
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    return "'" + str(v).replace("\\", "\\\\").replace("'", "\\'") + "'"


def mapa(d: dict | None) -> str:
    d = {k: v for k, v in (d or {}).items() if v is not None}
    if not d:
        return "cast(map() AS map<string,string>)"
    return "map(" + ", ".join(f"{lit(k)}, {lit(v)}" for k, v in d.items()) + ")"


def colunas_ddl(ddl: str) -> list[tuple[str, str]]:
    """'a STRING, b MAP<STRING,STRING>' -> [('a', 'STRING'), ('b', 'MAP<STRING,STRING>')] (vírgulas de topo)."""
    out, nivel, atual = [], 0, ""
    for ch in ddl + ",":
        if ch in "<(":
            nivel += 1
        elif ch in ">)":
            nivel -= 1
        if ch == "," and nivel == 0:
            nome, tipo = atual.strip().split(" ", 1)
            out.append((nome, tipo.strip()))
            atual = ""
        else:
            atual += ch
    return out


class Destino:
    """Grava as tabelas no schema sintético (CREATE OR REPLACE TABLE)."""

    def __init__(self, sql, schema: str):
        self.sql, self.S = sql, schema

    def t(self, nome: str) -> str:
        return f"{self.S}.{nome}"

    def valores(self, nome: str, cols: list[str], rows: list[list[str]], ddl: str) -> None:
        self.sql(f"CREATE OR REPLACE TABLE {self.t(nome)} ({ddl})")
        for i in range(0, len(rows), 200):
            vals = ",\n".join("(" + ", ".join(r) + ")" for r in rows[i:i + 200])
            self.sql(f"INSERT INTO {self.t(nome)} ({', '.join(cols)}) VALUES {vals}")

    def select(self, nome: str, corpo: str) -> None:
        self.sql(f"CREATE OR REPLACE TABLE {self.t(nome)} AS\n{corpo}")


class DestinoCte(Destino):
    """Monta cada tabela como CTE (`les_<nome>`): nada é criado no workspace."""

    def __init__(self):
        super().__init__(None, "")
        self.ctes: list[tuple[str, str]] = []

    def t(self, nome: str) -> str:
        return f"les_{nome}"

    def valores(self, nome, cols, rows, ddl):
        tipos = dict(colunas_ddl(ddl))
        sel = ", ".join(f"CAST({c} AS {tipos[c]}) AS {c}" for c in cols)
        if rows:
            vals = ",\n".join("(" + ", ".join(r) + ")" for r in rows)
            corpo = f"SELECT {sel} FROM VALUES {vals} AS v({', '.join(cols)})"
        else:
            corpo = "SELECT " + ", ".join(f"CAST(NULL AS {tipos[c]}) AS {c}" for c in cols) + " WHERE false"
        self.ctes.append((self.t(nome), corpo))

    def select(self, nome, corpo):
        self.ctes.append((self.t(nome), corpo))

    def prefixo(self) -> str:
        return ",\n".join(f"{n} AS (\n{c}\n)" for n, c in self.ctes)


def resolve(p: dict, estado: dict) -> dict:
    hub = estado["workspace_id"]
    ws = {w["id"]: w for w in p["workspaces"]}
    ws["hub"].update(id=hub, url=estado["workspace_url"])
    p["ws_ids"] = {k: v["id"] for k, v in ws.items()}
    fix = lambda w: p["ws_ids"].get(w, w)  # noqa: E731
    for c in p["clusters"]:
        c["ws"] = fix(c["ws"])
        if c["id"] == "real":
            c["id"] = estado["cluster_id"]
    for j in p["jobs"]:
        j["ws"] = fix(j["ws"])
        if j["id"] == "real":
            j["id"] = estado["job_id"]
    for k in ("submit_runs", "pipelines", "warehouses", "data_classification", "tabelas", "tabelas_sem_leitura", "pools", "picos",
              "serving", "lakebase"):
        for x in p.get(k, []):
            x["ws"] = fix(x["ws"])
    for x in p["warehouses"]:
        if x["id"] == "real_wh":
            x["id"] = estado.get("warehouse_id") or "les-wh-real"
    for x in p.get("audit_uc", []) + p.get("notebooks", []):
        x["ws"] = fix(x["ws"])
    p["estado"] = estado
    return p


def dims(d: Destino, p: dict) -> None:
    # --- workspaces, preços, clusters, jobs, pipelines (dimensões) --------------------------
    d.valores("workspaces_latest", ["account_id", "workspace_id", "workspace_name", "workspace_url", "create_time", "status"],
              [[lit(ACCT), lit(w["id"]), lit(w["nome"]), lit(w.get("url")), "timestamp'2024-01-15 00:00:00'", lit("RUNNING")]
               for w in p["workspaces"]],
              "account_id STRING, workspace_id STRING, workspace_name STRING, workspace_url STRING, create_time TIMESTAMP, status STRING")
    d.valores("list_prices", ["account_id", "price_start_time", "price_end_time", "sku_name", "cloud", "currency_code", "usage_unit", "pricing"],
              [[lit(ACCT), "timestamp'2020-01-01 00:00:00'", "NULL", lit(s), lit(p["cloud"]), "'USD'", "'DBU'",
                f"named_struct('default', cast({v} AS decimal(38,18)), 'promotional', named_struct('default', cast({v} AS decimal(38,18))), "
                f"'effective_list', named_struct('default', cast({v} AS decimal(38,18))))"] for s, v in p["precos_usd_dbu"].items()],
              "account_id STRING, price_start_time TIMESTAMP, price_end_time TIMESTAMP, sku_name STRING, cloud STRING, currency_code STRING, "
              "usage_unit STRING, pricing STRUCT<default: DECIMAL(38,18), promotional: STRUCT<default: DECIMAL(38,18)>, effective_list: STRUCT<default: DECIMAL(38,18)>>")
    # Preço do contrato (vazio como na conta de demo, a menos que o preset defina contrato_desconto) e
    # custo de VM medido (vazio: o adaptador estima pelo preço de VM).
    desc = p.get("contrato_desconto")
    d.valores("account_prices", ["account_id", "price_start_time", "price_end_time", "sku_name", "cloud", "currency_code", "usage_unit", "pricing"],
              [[lit(ACCT), "timestamp'2020-01-01 00:00:00'", "NULL", lit(s), lit(p["cloud"]), "'USD'", "'DBU'",
                f"named_struct('default', cast({v * (1 - float(desc))} AS decimal(38,18)))"] for s, v in p["precos_usd_dbu"].items()] if desc else [],
              "account_id STRING, price_start_time TIMESTAMP, price_end_time TIMESTAMP, sku_name STRING, cloud STRING, currency_code STRING, "
              "usage_unit STRING, pricing STRUCT<default: DECIMAL(38,18)>")
    d.valores("cloud_infra_cost", ["cloud", "record_id", "account_id", "workspace_id", "usage_date", "cost", "currency_code", "usage_metadata"], [],
              "cloud STRING, record_id STRING, account_id STRING, workspace_id STRING, usage_date DATE, cost DECIMAL(38,18), currency_code STRING, "
              "usage_metadata STRUCT<cluster_id: STRING, warehouse_id: STRING, instance_pool_id: STRING>")
    d.valores("_d_clusters",
              ["account_id", "workspace_id", "cluster_id", "cluster_name", "owned_by", "create_time", "delete_time", "driver_node_type",
               "worker_node_type", "worker_count", "min_autoscale_workers", "max_autoscale_workers", "auto_termination_minutes", "tags",
               "cluster_source", "dbr_version", "change_time", "change_date", "data_security_mode", "policy_id", "gcp_attributes",
               "worker_instance_pool_id", "aws_attributes", "azure_attributes"],
              [[lit(ACCT), lit(c["ws"]), lit(c["id"]), lit(c["nome"]), lit(p["usuarios_ficticios"][i % len(p["usuarios_ficticios"])]),
                "timestamp'2025-03-01 10:00:00'", "NULL", lit(c["node"]), lit(c["node"]), "NULL", "2", "8", lit(c["autoterm"]), mapa(c.get("tags")),
                lit("UI" if i % 3 else "API"), "'15.4.x-scala2.12'", "timestamp'2025-10-01 10:00:00'", "date'2025-10-01'", "'USER_ISOLATION'",
                lit(c.get("policy")),
                f"named_struct('use_preemptible_executors', false, 'availability', {lit(c.get('availability') or DISP_PADRAO)}, 'local_ssd_count', 0)",
                lit(c.get("pool")), AWS_NULO, AZURE_NULO]
               for i, c in enumerate(p["clusters"])],
              "account_id STRING, workspace_id STRING, cluster_id STRING, cluster_name STRING, owned_by STRING, create_time TIMESTAMP, "
              "delete_time TIMESTAMP, driver_node_type STRING, worker_node_type STRING, worker_count BIGINT, min_autoscale_workers BIGINT, "
              "max_autoscale_workers BIGINT, auto_termination_minutes BIGINT, tags MAP<STRING,STRING>, cluster_source STRING, dbr_version STRING, "
              "change_time TIMESTAMP, change_date DATE, data_security_mode STRING, policy_id STRING, "
              "gcp_attributes STRUCT<use_preemptible_executors: BOOLEAN, availability: STRING, local_ssd_count: BIGINT>, "
              "worker_instance_pool_id STRING, aws_attributes STRUCT<first_on_demand: BIGINT, availability: STRING>, "
              "azure_attributes STRUCT<first_on_demand: BIGINT, availability: STRING, spot_bid_max_price: DOUBLE>")
    jobs = []
    for i, j in enumerate(p["jobs"]):
        tags = dict(j.get("tags") or {})
        if j.get("area"):
            tags["area"] = j["area"]
        dono = p["usuarios_ficticios"][(i + 2) % len(p["usuarios_ficticios"])] if j["ws"] != p["ws_ids"]["hub"] else None
        saude = (f"array(named_struct('metric', 'RUN_DURATION_SECONDS', 'operator', 'GREATER_THAN', 'value', CAST({int(j['alerta_duracao_s'])} AS BIGINT)))"
                 if j.get("alerta_duracao_s") else "CAST(array() AS array<struct<metric: string, operator: string, value: bigint>>)")
        jobs.append([lit(ACCT), lit(j["ws"]), lit(j["id"]), lit(j["nome"]), "NULL", mapa(tags), lit(SP_ETL),
                     "timestamp'2025-09-01 08:00:00'", "NULL", lit(f"Job {j['nome']}"), lit(j["trigger"]), lit(SP_ETL),
                     lit(dono or "demo@example.com"), lit(bool(j.get("pausado"))),
                     f"named_struct('kind', {lit(j.get('deployment'))}, 'metadata_file_path', CAST(NULL AS STRING))",
                     "timestamp'2025-02-01 08:00:00'", lit(int(j.get("timeout_s") or 0)), saude])
    d.valores("jobs", ["account_id", "workspace_id", "job_id", "name", "creator_id", "tags", "run_as", "change_time", "delete_time",
                       "description", "trigger_type", "run_as_user_name", "creator_user_name", "paused", "deployment", "create_time",
                       "timeout_seconds", "health_rules"], jobs,
              "account_id STRING, workspace_id STRING, job_id STRING, name STRING, creator_id STRING, tags MAP<STRING,STRING>, run_as STRING, "
              "change_time TIMESTAMP, delete_time TIMESTAMP, description STRING, trigger_type STRING, run_as_user_name STRING, "
              "creator_user_name STRING, paused BOOLEAN, deployment STRUCT<kind: STRING, metadata_file_path: STRING>, create_time TIMESTAMP, "
              "timeout_seconds BIGINT, health_rules ARRAY<STRUCT<metric: STRING, operator: STRING, value: BIGINT>>")
    d.valores("pipelines", ["workspace_id", "pipeline_id", "pipeline_type", "name", "created_by", "run_as", "tags", "settings",
                            "change_time", "delete_time", "account_id", "create_time"],
              [[lit(x["ws"]), lit(x["id"]), "'ETL_PIPELINE'", lit(x["nome"]), lit(SP_ETL), lit(SP_ETL), mapa({"area": x.get("area")}),
                f"named_struct('photon', true, 'development', false, 'continuous', {lit(x['continuo'])}, 'serverless', {lit(x['serverless'])}, "
                f"'edition', {lit(x['edicao'])}, 'channel', 'CURRENT')", "timestamp'2025-08-01 00:00:00'", "NULL", lit(ACCT),
                "timestamp'2025-01-10 00:00:00'"] for x in p["pipelines"]],
              "workspace_id STRING, pipeline_id STRING, pipeline_type STRING, name STRING, created_by STRING, run_as STRING, "
              "tags MAP<STRING,STRING>, settings STRUCT<photon: BOOLEAN, development: BOOLEAN, continuous: BOOLEAN, serverless: BOOLEAN, "
              "edition: STRING, channel: STRING>, change_time TIMESTAMP, delete_time TIMESTAMP, account_id STRING, create_time TIMESTAMP")


def catalogo(d: Destino, p: dict, cfg: dict) -> None:
    """Warehouses, pools, tarefas, information_schema, métricas de storage, PO e audit (marco 2)."""
    d.valores("warehouses", ["account_id", "workspace_id", "warehouse_id", "warehouse_name", "warehouse_type", "warehouse_channel",
                             "warehouse_size", "min_clusters", "max_clusters", "auto_stop_minutes", "tags", "change_time",
                             "delete_time", "created_by"],
              [[lit(ACCT), lit(x["ws"]), lit(x["id"]), lit(x["nome"]), lit(x["tipo"]), "'CURRENT'",
                lit(str(x["tamanho"]).upper().replace("-", "_")), lit(int(x.get("min_clusters", 1))), lit(int(x.get("max_clusters", 2))),
                lit(int(x["auto_stop"])), mapa({**(x.get("tags") or {}), "area": x.get("area")}), "timestamp'2025-09-01 00:00:00'", "NULL",
                lit(SP_ETL)] for x in p["warehouses"]],
              "account_id STRING, workspace_id STRING, warehouse_id STRING, warehouse_name STRING, warehouse_type STRING, "
              "warehouse_channel STRING, warehouse_size STRING, min_clusters BIGINT, max_clusters BIGINT, auto_stop_minutes BIGINT, "
              "tags MAP<STRING,STRING>, change_time TIMESTAMP, delete_time TIMESTAMP, created_by STRING")
    d.valores("instance_pools", ["account_id", "workspace_id", "instance_pool_id", "change_time", "create_time", "delete_time",
                                 "instance_pool_name", "tags", "node_type", "idle_instance_autotermination_minutes",
                                 "min_idle_instances", "max_capacity"],
              [[lit(ACCT), lit(x["ws"]), lit(x["id"]), "timestamp'2025-09-01 00:00:00'", "timestamp'2025-01-01 00:00:00'", "NULL",
                lit(x["nome"]), mapa({}), lit(x["node"]), lit(int(x["autoterm"])), lit(int(x["min_idle"])), lit(int(x["max"]))]
               for x in p.get("pools", [])],
              "account_id STRING, workspace_id STRING, instance_pool_id STRING, change_time TIMESTAMP, create_time TIMESTAMP, "
              "delete_time TIMESTAMP, instance_pool_name STRING, tags MAP<STRING,STRING>, node_type STRING, "
              "idle_instance_autotermination_minutes BIGINT, min_idle_instances BIGINT, max_capacity BIGINT")
    cadeias = {c["job"]: c["tarefas"] for c in p.get("cadeias", [])}
    tarefas = []
    for j in p["jobs"]:
        ts = cadeias.get(j["id"], ["main"])
        for i, t in enumerate(ts):
            dep = f"array({lit(ts[i - 1])})" if i else "CAST(array() AS array<string>)"
            tarefas.append([lit(ACCT), lit(j["ws"]), lit(j["id"]), lit(t), dep, "timestamp'2025-09-01 00:00:00'", "NULL", "0"])
    d.valores("job_tasks", ["account_id", "workspace_id", "job_id", "task_key", "depends_on_keys", "change_time", "delete_time",
                            "timeout_seconds"], tarefas,
              "account_id STRING, workspace_id STRING, job_id STRING, task_key STRING, depends_on_keys ARRAY<STRING>, "
              "change_time TIMESTAMP, delete_time TIMESTAMP, timeout_seconds BIGINT")
    cat, est = p["catalogo_ficticio"], p["estado"]
    gerenciadas = [f"{cat}.{t['nome']}" for t in p["tabelas"]] + [
        f"{cat}.{g['prefixo']}{k:02d}" for g in p["tabelas_sem_leitura"] if not g["prefixo"].startswith("sandbox:")
        for k in range(1, int(g["n"]) + 1)]
    reais = [x for x in (est.get("tabela_quarentena"), est.get("schema_po") and f"{est['schema_po']}.vendas_demo") if x]
    ext = p["tabelas_externas"]
    externas = [f"{cat}.{ext['prefixo']}{k:02d}" for k in range(1, int(ext["n"]) + 1)]
    linhas = [[lit(t.split('.')[0]), lit(t.split('.')[1]), lit(t.split('.')[2]), "'MANAGED'", lit(SP_ETL),
               "timestamp'2026-11-01 00:00:00'", "'DELTA'"] for t in gerenciadas + reais]
    linhas += [[lit(t.split('.')[0]), lit(t.split('.')[1]), lit(t.split('.')[2]), "'EXTERNAL'", lit(SP_ETL),
                "timestamp'2025-06-01 00:00:00'", "'PARQUET'"] for t in externas]
    d.valores("information_schema_tables", ["table_catalog", "table_schema", "table_name", "table_type", "table_owner",
                                            "last_altered", "data_source_format"], linhas,
              "table_catalog STRING, table_schema STRING, table_name STRING, table_type STRING, table_owner STRING, "
              "last_altered TIMESTAMP, data_source_format STRING")
    colunas = []
    for x in p.get("particionadas", []):
        c, sch, nome = f"{cat}.{x['nome']}".split(".")
        for i, col in enumerate(["id"] + list(x["colunas"])):
            colunas.append([lit(c), lit(sch), lit(nome), lit(col), lit(i + 1), "'STRING'",
                            "NULL" if i == 0 else lit(i - 1)])
    d.valores("information_schema_columns", ["table_catalog", "table_schema", "table_name", "column_name", "ordinal_position",
                                             "data_type", "partition_index"], colunas,
              "table_catalog STRING, table_schema STRING, table_name STRING, column_name STRING, ordinal_position INT, "
              "data_type STRING, partition_index INT")
    gb = 1024 ** 3
    infl = {f"{cat}.{m['nome']}": m for m in p.get("metricas_storage", [])}
    met = []
    for t in gerenciadas + reais:
        m = infl.get(t, {"gb_ativos": 3, "gb_time_travel": 0.5, "gb_vacuumable": 0.2, "arquivos": 120})
        c, sch, nome = t.split(".")
        met.append(["date_sub(current_date(), 1)", lit(ACCT), "'les-demo-metastore'", lit(c), lit(sch), lit(nome), "'MANAGED_TABLE'",
                    lit(SP_ETL), lit(int(m["gb_ativos"] * gb)), lit(int(m["arquivos"])), lit(int(m["gb_time_travel"] * gb)),
                    lit(int(m["gb_vacuumable"] * gb))])
    for t in gerenciadas:
        m = infl.get(t)
        if m and m.get("gb_dia"):
            c, sch, nome = t.split(".")
            antes = max(0.1, float(m["gb_ativos"]) - float(m["gb_dia"]) * 28)
            met.append(["date_sub(current_date(), 29)", lit(ACCT), "'les-demo-metastore'", lit(c), lit(sch), lit(nome), "'MANAGED_TABLE'",
                        lit(SP_ETL), lit(int(antes * gb)), lit(int(m["arquivos"] * antes / float(m["gb_ativos"]))),
                        lit(int(m["gb_time_travel"] * gb)), lit(int(m["gb_vacuumable"] * gb))])
    d.valores("table_metrics_history", ["snapshot_date", "account_id", "metastore_id", "catalog_name", "schema_name", "table_name",
                                        "table_type", "table_owner", "active_bytes", "active_files", "time_travel_bytes",
                                        "vacuumable_bytes"], met,
              "snapshot_date DATE, account_id STRING, metastore_id STRING, catalog_name STRING, schema_name STRING, table_name STRING, "
              "table_type STRING, table_owner STRING, active_bytes BIGINT, active_files BIGINT, time_travel_bytes BIGINT, vacuumable_bytes BIGINT")
    po = [t for t in gerenciadas if ".".join(t.split(".")[:2]) in p.get("po_schemas", [])]
    d.valores("predictive_optimization_operations_history",
              ["account_id", "workspace_id", "start_time", "catalog_name", "schema_name", "table_name", "operation_type", "operation_status",
               "usage_unit", "usage_quantity"],
              [[lit(ACCT), lit(p["ws_ids"]["4100000000000102"] if "4100000000000102" in p["ws_ids"] else "4100000000000102"),
                f"current_timestamp() - INTERVAL {dd} DAYS", lit(t.split('.')[0]), lit(t.split('.')[1]), lit(t.split('.')[2]),
                lit(op), "'SUCCESSFUL'", "'ESTIMATED_DBU'", "0.4"] for t in po for dd in (2, 9, 16) for op in ("COMPACTION", "VACUUM")],
              "account_id STRING, workspace_id STRING, start_time TIMESTAMP, catalog_name STRING, schema_name STRING, table_name STRING, "
              "operation_type STRING, operation_status STRING, usage_unit STRING, usage_quantity DECIMAL(38,18)")
    audit(d, p)


def _ui(usuarios: str, expr: str) -> str:
    return f"named_struct('email', element_at({usuarios}, CAST(1 + pmod({expr}, size({usuarios})) AS INT)), 'subject_name', CAST(NULL AS STRING))"


OK_200 = "named_struct('status_code', 200, 'error_message', CAST(NULL AS STRING), 'result', CAST(NULL AS STRING))"


def audit(d: Destino, p: dict) -> None:
    """Audit: eventos do Unity Catalog em nível de conta (workspace_id = '0', o workspace de origem em
    request_params, como na conta real) para o C09 e submissões do orquestrador externo (C15)."""
    dias = int(p["dias_historico"])
    usuarios = "array(" + ", ".join(lit(u) for u in p["usuarios_ficticios"]) + ")"
    uc = ", ".join(f"({lit(x['ws'])}, {lit(x['catalogo'])}, {lit(x['schema'])}, {lit(x['padrao'])}, {lit(x.get('prefixo', 't_'))}, "
                   f"{int(x.get('nomes', 1))}, {int(x['por_dia'])})" for x in p["audit_uc"])
    cats = ", ".join(f"({lit(x['ws'])}, {lit(c)}, {lit(p['catalogos_uc'][c])})"
                     for c, x in {x["catalogo"]: x for x in p["audit_uc"]}.items())
    partes = [f"""SELECT '{ACCT}' AS account_id, '0' AS workspace_id,
       timestampadd(SECOND, 1800 + k * 97 + CASE WHEN acao = 'deleteTable' THEN -60 ELSE 0 END, CAST(date_sub(current_date(), dia) AS TIMESTAMP)) AS event_time,
       date_sub(current_date(), dia) AS event_date, 'unityCatalog' AS service_name, acao AS action_name,
       CASE WHEN acao = 'createTable'
            THEN map('workspace_id', ws, 'catalog_name', catalogo, 'schema_name', sch, 'name', nome, 'metastore_id', 'les-demo-metastore')
            ELSE map('workspace_id', ws, 'full_name_arg', concat(catalogo, '.', sch, '.', nome)) END AS request_params,
       {_ui(usuarios, 'k + dia')} AS user_identity, {OK_200} AS response
FROM (SELECT u.*, d.dia, k.k,
             CASE WHEN u.padrao = 'safra'
                  THEN concat(u.prefixo, date_format(date_sub(current_date(), d.dia), 'yyyyMMdd'), CASE WHEN k.k > 0 THEN concat('_', k.k) ELSE '' END)
                  ELSE concat(u.prefixo, pmod(k.k + d.dia * u.por_dia, u.nomes)) END AS nome
      FROM VALUES {uc} AS u(ws, catalogo, sch, padrao, prefixo, nomes, por_dia)
      LATERAL VIEW explode(sequence(1, {dias})) d AS dia
      LATERAL VIEW explode(sequence(0, u.por_dia - 1)) k AS k) e
LATERAL VIEW explode(CASE WHEN padrao = 'safra' AND pmod(k, 2) = 1 THEN array('createTable')
                          ELSE array('deleteTable', 'createTable') END) a AS acao""",
              f"""SELECT '{ACCT}', '0', timestampadd(MINUTE, 5, CAST(date_sub(current_date(), d.dia) AS TIMESTAMP)), date_sub(current_date(), d.dia),
       'unityCatalog', 'getCatalog', map('workspace_id', c.ws, 'name_arg', c.catalogo), {_ui(usuarios, 'd.dia')},
       named_struct('status_code', 200, 'error_message', CAST(NULL AS STRING),
                    'result', to_json(named_struct('id', c.catalog_id, 'name', c.catalogo, 'catalog_type', 'MANAGED_CATALOG')))
FROM VALUES {cats} AS c(ws, catalogo, catalog_id) LATERAL VIEW explode(sequence(1, {dias})) d AS dia"""]
    nbs = [x for x in p.get("notebooks", [])]
    if nbs:
        vals = []
        for x in nbs:
            if x["tipo"] == "stream":
                t = x["topico"]
                texto = (f"df = spark.readStream.format('kafka').option('subscribe', '{t}').load()\n"
                         f"q = (df.writeStream.option('checkpointLocation', '/Volumes/chk/{t}')\n"
                         f"     .trigger(processingTime='1 minute').toTable('{x.get('tabela') or t}'))\nq.awaitTermination()")
                vals.append((x, "python", 1, 0, texto))
            else:
                texto = ("SELECT loja, sum(valor) FROM vendas WHERE data >= current_date() - 7 GROUP BY loja" if x["linguagem"] == "sql"
                         else "df = spark.table('vendas').groupBy('loja').agg(F.sum('valor'))\ndisplay(df)")
                vals.append((x, x["linguagem"], int(x["comandos_dia"]), float(x["seg"]), texto))
        nb = ", ".join(f"({lit(x['ws'])}, {lit(x['id'])}, {lit(x['cluster'])}, {lit(x['tipo'])}, {lit(x['usuario'])}, {lit(ling)}, "
                       f"{n}, {seg}, {lit(texto)}, {int(float(x.get('janela_h', 9)) * 3600)})" for x, ling, n, seg, texto in vals)
        partes.append(f"""SELECT '{ACCT}', n.ws,
       timestampadd(SECOND, CASE WHEN n.tipo = 'stream' THEN 300 + CASE WHEN acao = 'runCommand' THEN 20 ELSE 0 END
                                 ELSE 32400 + CAST(k * n.janela / n.comandos AS INT) + pmod(abs(xxhash64(n.id, d.dia, k)), 300) END,
                    CAST(date_sub(current_date(), d.dia) AS TIMESTAMP)),
       date_sub(current_date(), d.dia), 'notebook', acao,
       CASE WHEN acao = 'attachNotebook' THEN map('notebookId', n.id, 'clusterId', n.cluster, 'path', concat('/Users/', n.usuario, '/nb_', n.id))
            ELSE map('notebookId', n.id, 'clusterId', n.cluster, 'commandLanguage', n.ling, 'commandText', n.texto, 'status', 'finished',
                     'executionTime', CAST(round(n.seg * (0.7 + pmod(abs(xxhash64(n.id, d.dia, k, 's')), 61) / 100.0), 3) AS STRING)) END,
       named_struct('email', n.usuario, 'subject_name', CAST(NULL AS STRING)), {OK_200}
FROM VALUES {nb} AS n(ws, id, cluster, tipo, usuario, ling, comandos, seg, texto, janela)
LATERAL VIEW explode(sequence(1, {dias})) d AS dia
LATERAL VIEW explode(sequence(0, n.comandos - 1)) kk AS k
LATERAL VIEW explode(CASE WHEN n.tipo = 'stream' THEN array('attachNotebook', 'runCommand') ELSE array('runCommand') END) a AS acao
WHERE n.tipo = 'stream' OR dayofweek(date_sub(current_date(), d.dia)) NOT IN (1, 7)""")
    if p["submit_runs"]:
        partes.append(f"""SELECT '{ACCT}', s.ws, timestampadd(HOUR, 3, CAST(date_sub(current_date(), d.dia) AS TIMESTAMP)), date_sub(current_date(), d.dia),
       'jobs', 'submitRun', map('run_name', concat(s.dag, '__', date_format(date_sub(current_date(), d.dia), 'yyyy-MM-dd')), 'existing_cluster_id', s.cluster),
       named_struct('email', 'sp-orquestrador@aurora.example', 'subject_name', CAST(NULL AS STRING)), {OK_200}
FROM VALUES {", ".join(f"({lit(x['dag'])}, {lit(x['ws'])}, {lit(x['cluster'])})" for x in p['submit_runs'])} AS s(dag, ws, cluster)
LATERAL VIEW explode(sequence(1, {dias})) d AS dia""")
    d.select("audit", "\nUNION ALL\n".join(partes))


CONSUMO = ["workspace_id", "sku_name", "produto", "cluster_id", "job_id", "warehouse_id", "dlt_pipeline_id", "area",
           "demo", "dbu_dia", "comercial", "serverless", "node_type", "catalog_id", "budget_policy_id",
           "endpoint_id", "endpoint_name", "project_id", "performance_target", "serving_type", "offering_type",
           "lakebase_compute_type", "run_as", "dia_ini", "dia_fim"]
CONSUMO_DDL = ("workspace_id STRING, sku_name STRING, produto STRING, cluster_id STRING, job_id STRING, warehouse_id STRING, "
               "dlt_pipeline_id STRING, area STRING, demo STRING, dbu_dia DOUBLE, comercial BOOLEAN, serverless BOOLEAN, "
               "node_type STRING, catalog_id STRING, budget_policy_id STRING, endpoint_id STRING, endpoint_name STRING, "
               "project_id STRING, performance_target STRING, serving_type STRING, offering_type STRING, "
               "lakebase_compute_type STRING, run_as STRING, dia_ini INT, dia_fim INT")


def cons(**kw) -> list[str]:
    """Linha de consumo diário (base do billing sintético); colunas ausentes ficam NULL."""
    return [lit(kw.get(c)) for c in CONSUMO]


def auxiliares(d: Destino, p: dict) -> None:
    sched, consumo, nos, lin = [], [], [], []
    ap = {c["id"]: c for c in p["clusters"]}
    for i, j in enumerate(p["jobs"]):
        kind = "ap" if j["cluster"] in ap else j["cluster"]
        cont = bool(j.get("continuo"))
        n, dur = (1, 1440.0) if cont else (int(j["execucoes_dia"]), float(j["duracao_min"]))
        longa, pct_longa = float(j.get("duracao_longa_min") or dur), int(j.get("pct_longas") or 0)
        sched.append([lit(j["ws"]), lit(j["id"]), "'JOB_RUN'", lit(j["nome"]), lit(kind), lit(j["cluster"] if kind == "ap" else None),
                      lit(n), lit(dur), lit(int(j["sucesso_pct"])), lit(cont), lit((i * 7) % 5), lit(j["trigger"]),
                      lit(longa), lit(pct_longa), lit(int(j.get("workers", 2))), lit(j.get("node", "n2-standard-8")),
                      lit(float(j.get("partida_min", 4))), lit(float(j.get("cpu", 45))),
                      lit(int(j.get("pausado_ha_dias") or 0)), lit(int(j.get("falha_ha_dias") or 0)), lit(j.get("availability") or DISP_PADRAO)])
        if kind in ("job", "serverless"):
            sku = "PREMIUM_JOBS_COMPUTE" if kind == "job" else "PREMIUM_JOBS_SERVERLESS_COMPUTE_US_EAST4"
            tags = dict(j.get("tags") or {})
            media = dur * (100 - pct_longa) / 100 + longa * pct_longa / 100
            consumo.append(cons(workspace_id=j["ws"], sku_name=sku, produto="JOBS", job_id=j["id"], area=j.get("area"),
                                demo=tags.get("les_demo"), dbu_dia=round(n * media / 60 * float(j["dbu_h"]), 3), comercial=False,
                                serverless=kind == "serverless", budget_policy_id=j.get("budget_policy"), run_as=SP_ETL,
                                performance_target=(j.get("performance_target") or "STANDARD") if kind == "serverless" else None))
    for s in p["submit_runs"]:
        sched.append([lit(s["ws"]), "NULL", "'SUBMIT_RUN'", lit(s["dag"]), "'ap'", lit(s["cluster"]), lit(int(s["execucoes_dia"])),
                      lit(float(s["duracao_min"])), "100", "false", lit(int(s["hora"]) * 60), "'ONE_TIME'",
                      lit(float(s["duracao_min"])), "0", "0", "NULL", "0.0", "0.0", "0", "0", "NULL"])
    for i, c in enumerate(p["clusters"]):
        horas = 24 if c["ligado"] == "24x7" else 12
        consumo.append(cons(workspace_id=c["ws"], sku_name="PREMIUM_ALL_PURPOSE_COMPUTE", produto="ALL_PURPOSE", cluster_id=c["id"],
                            area=(c.get("tags") or {}).get("area"), demo=(c.get("tags") or {}).get("les_demo"),
                            dbu_dia=float(c["dbu_h"]) * horas, comercial=c["ligado"] == "comercial", serverless=False, node_type=c["node"],
                            run_as=p["usuarios_ficticios"][i % len(p["usuarios_ficticios"])]))
        nos.append([lit(c["ws"]), lit(c["id"]), lit(c["ligado"]), lit(c["ocupado"][0]), lit(c["ocupado"][1]), lit(float(c["cpu"])), lit(c["node"])])
    for x in p["pipelines"]:
        sku = "PREMIUM_DLT_ADVANCED_COMPUTE" if x["serverless"] else "PREMIUM_DLT_PRO_COMPUTE"
        dbu = x.get("dbu_dia") or float(x["dbu_h"]) * 24
        consumo.append(cons(workspace_id=x["ws"], sku_name=sku, produto="DLT", dlt_pipeline_id=x["id"], area=x.get("area"),
                            dbu_dia=float(dbu), comercial=False, serverless=x["serverless"], budget_policy_id=x.get("budget_policy"),
                            run_as=SP_ETL, performance_target=(x.get("performance_target") or "STANDARD") if x["serverless"] else None))
    for x in p["warehouses"]:
        consumo.append(cons(workspace_id=x["ws"], sku_name=x["sku"], produto="SQL", warehouse_id=x["id"], area=x.get("area"),
                            dbu_dia=float(x["dbu_dia"]), comercial=False, serverless="SERVERLESS" in x["sku"],
                            budget_policy_id=x.get("budget_policy")))
    for x in p["data_classification"]:
        consumo.append(cons(workspace_id=x["ws"], sku_name="PREMIUM_JOBS_SERVERLESS_COMPUTE_US_EAST4", produto="DATA_CLASSIFICATION",
                            area=x.get("area"), dbu_dia=float(x["dbu_dia"]), comercial=False, serverless=True,
                            catalog_id=p["catalogos_uc"].get(x.get("catalogo"))))
    consumo += servicos(d, p)
    # Picos de gasto (C42): consumo extra só em alguns dias recentes (dias = [mais antigo, mais recente], em dias atrás).
    for x in p.get("picos", []):
        consumo.append(cons(workspace_id=x["ws"], sku_name=x["sku"], produto=x["produto"], job_id=x.get("job_id"), area=x.get("area"),
                            dbu_dia=float(x["dbu_dia"]), comercial=False, serverless="SERVERLESS" in x["sku"], run_as=SP_ETL,
                            dia_ini=int(x["dias"][1]), dia_fim=int(x["dias"][0])))
    cat, sand = p["catalogo_ficticio"], p["catalogo_sandbox"]
    tipo_prod = lambda w: ("PIPELINE" if str(w).startswith("les-pipe")  # noqa: E731
                           else "NOTEBOOK" if w == "notebook" or str(w).startswith("nb:") else "JOB")
    ent_prod = lambda w: str(w)[3:] if str(w).startswith("nb:") else w  # noqa: E731
    tipos_leitura = {"job": "JOB", "dashboard": "DASHBOARD_V3", "genie": "GENIE", "query": "DBSQL_QUERY", "notebook": "NOTEBOOK"}
    # Janela de leitura (C45): hora_ini/hora_fim locais viram segundos UTC desde a meia-noite (horas_utc_local).
    off = int(p.get("horas_utc_local") or 0)
    janela = lambda r: (["0", "86400"] if r.get("hora_ini") is None  # noqa: E731
                        else [lit((int(r["hora_ini"]) + off) * 3600), lit((int(r["hora_fim"]) - int(r["hora_ini"])) * 3600)])
    for t in p["tabelas"]:
        nome = f"{cat}.{t['nome']}"
        lin.append([lit(nome), lit(t["ws"]), "'escrita'", lit(int(t["escritas_dia"])), lit(tipo_prod(t["escreve"])),
                    lit(ent_prod(t["escreve"])), "1", "0", "86400"])
        for r in t["leituras"]:
            lin.append([lit(nome), lit(t["ws"]), "'leitura'", lit(int(r["por_dia"])), lit(tipos_leitura[r["tipo"]]),
                        lit(r.get("id") or f"{r['tipo']}-{hashlib.md5(nome.encode()).hexdigest()[:6]}"),
                        lit(int(r.get("leitores") or (3 if r["tipo"] != "job" else 1)))] + janela(r))
    est = p.get("estado") or {}
    if est.get("tabela_quarentena"):
        lin.append([lit(est["tabela_quarentena"]), lit(p["ws_ids"]["hub"]), "'escrita'", "1", "'JOB'", lit(est["job_id"]), "1", "0", "86400"])
    for g in p["tabelas_sem_leitura"]:
        pref = g["prefixo"].replace("sandbox:", f"{sand}.") if g["prefixo"].startswith("sandbox:") else f"{cat}.{g['prefixo']}"
        for k in range(1, int(g["n"]) + 1):
            esc = g["escreve"] if g["escreve"] != "notebook" else "nb-safras"
            lin.append([lit(f"{pref}{k:02d}"), lit(g["ws"]), "'escrita'", "1", lit(tipo_prod(g["escreve"])), lit(esc), "1", "0", "86400"])
    d.valores("_d_sched", ["workspace_id", "job_id", "run_type", "run_name", "cluster_kind", "cluster_id", "execucoes_dia",
                           "duracao_min", "sucesso_pct", "continuo", "offset_min", "trigger_type", "duracao_longa_min", "pct_longas",
                           "workers", "node_type", "partida_min", "cpu", "pausado_ha_dias", "falha_ha_dias", "availability"], sched,
              "workspace_id STRING, job_id STRING, run_type STRING, run_name STRING, cluster_kind STRING, cluster_id STRING, execucoes_dia INT, "
              "duracao_min DOUBLE, sucesso_pct INT, continuo BOOLEAN, offset_min INT, trigger_type STRING, duracao_longa_min DOUBLE, "
              "pct_longas INT, workers INT, node_type STRING, partida_min DOUBLE, cpu DOUBLE, pausado_ha_dias INT, falha_ha_dias INT, "
              "availability STRING")
    d.valores("_d_consumo", CONSUMO, consumo, CONSUMO_DDL)
    d.valores("_d_nos", ["workspace_id", "cluster_id", "ligado", "ocupado_ini", "ocupado_fim", "cpu", "node_type"], nos,
              "workspace_id STRING, cluster_id STRING, ligado STRING, ocupado_ini INT, ocupado_fim INT, cpu DOUBLE, node_type STRING")
    d.valores("_d_lin", ["tabela", "workspace_id", "evento", "por_dia", "entidade_tipo", "entidade_id", "leitores", "ini_s", "janela_s"], lin,
              "tabela STRING, workspace_id STRING, evento STRING, por_dia INT, entidade_tipo STRING, entidade_id STRING, leitores INT, "
              "ini_s INT, janela_s INT")


SERVING_DDL = ("served_entity_id STRING, account_id STRING, workspace_id STRING, created_by STRING, endpoint_name STRING, endpoint_id STRING, "
               "served_entity_name STRING, entity_type STRING, entity_name STRING, entity_version STRING, endpoint_config_version INT, "
               "task STRING, external_model_config STRUCT<provider: STRING>, "
               "foundation_model_config STRUCT<min_provisioned_throughput: BIGINT, max_provisioned_throughput: BIGINT>, "
               "custom_model_config STRUCT<min_concurrency: INT, max_concurrency: INT, compute_type: STRING>, "
               "feature_spec_config STRUCT<min_concurrency: INT, max_concurrency: INT, compute_type: STRING>, "
               "change_time TIMESTAMP, endpoint_delete_time TIMESTAMP")


def servicos(d: Destino, p: dict) -> list[list[str]]:
    """Model Serving, Lakebase e histórico de consultas dos warehouses (C18, C40 e C44). Devolve as linhas
    de consumo (billing) de serving e Lakebase, que entram no _d_consumo."""
    dias = int(p["dias_historico"])
    consumo, se, uso = [], [], []
    for x in p.get("serving", []):
        custom = x["entidade"] in ("CUSTOM_MODEL", "FEATURE_SPEC")
        cfg_c = (f"named_struct('min_concurrency', {int(x.get('min_concurrency', 0))}, 'max_concurrency', {int(x.get('max_concurrency', 8))}, "
                 f"'compute_type', {lit(x.get('compute', 'CPU'))})")
        nulo_c = "CAST(NULL AS STRUCT<min_concurrency: INT, max_concurrency: INT, compute_type: STRING>)"
        se.append([lit(f"{x['id']}-se"), lit(ACCT), lit(x["ws"]), lit(SP_ETL), lit(x["nome"]), lit(x["id"]), lit(f"{x['nome']}-1"),
                   lit(x["entidade"]), lit(x.get("modelo") or f"aurora_prod.ml.{x['nome'].replace('-', '_')}"), "'1'", "1",
                   lit(x.get("task")), "CAST(NULL AS STRUCT<provider: STRING>)",
                   (f"named_struct('min_provisioned_throughput', CAST({int(x.get('min_pt', 0))} AS BIGINT), "
                    f"'max_provisioned_throughput', CAST({int(x.get('max_pt', 100))} AS BIGINT))") if x["entidade"] == "FOUNDATION_MODEL"
                   else "CAST(NULL AS STRUCT<min_provisioned_throughput: BIGINT, max_provisioned_throughput: BIGINT>)",
                   cfg_c if x["entidade"] == "CUSTOM_MODEL" else nulo_c, cfg_c if x["entidade"] == "FEATURE_SPEC" else nulo_c,
                   "timestamp'2025-09-01 00:00:00'", "NULL"])
        sempre = not custom or int(x.get("min_concurrency", 0)) > 0 or x.get("oferta") == "PROVISIONED_THROUGHPUT"
        consumo.append(cons(workspace_id=x["ws"], sku_name="PREMIUM_SERVERLESS_REAL_TIME_INFERENCE_US_EAST4", produto="MODEL_SERVING",
                            endpoint_id=x["id"], endpoint_name=x["nome"], area=x.get("area"), dbu_dia=float(x["dbu_dia"]),
                            comercial=not sempre, serverless=True, serving_type=x["serving_type"], offering_type=x.get("oferta"),
                            run_as=SP_ETL))
        if x.get("log", True) and (x.get("requisicoes_dia") or x.get("uso_dias")):
            ini, fim = x.get("uso_dias") or [dias, 1]
            uso.append([lit(x["ws"]), lit(f"{x['id']}-se"), lit(int(x.get("requisicoes_dia") or 20)), lit(int(fim)), lit(int(ini))])
    for x in p.get("lakebase", []):
        consumo.append(cons(workspace_id=x["ws"], sku_name="PREMIUM_DATABASE_SERVERLESS_COMPUTE_US_EAST4", produto="LAKEBASE",
                            endpoint_id=x["endpoint"], project_id=x["id"], area=x.get("area"), dbu_dia=float(x["dbu_dia"]),
                            comercial=False, serverless=True, lakebase_compute_type=x.get("compute_type", "COMPUTE_NODE"), run_as=SP_ETL))
    d.valores("served_entities", ["served_entity_id", "account_id", "workspace_id", "created_by", "endpoint_name", "endpoint_id",
                                  "served_entity_name", "entity_type", "entity_name", "entity_version", "endpoint_config_version", "task",
                                  "external_model_config", "foundation_model_config", "custom_model_config", "feature_spec_config",
                                  "change_time", "endpoint_delete_time"], se, SERVING_DDL)
    d.valores("_d_uso", ["workspace_id", "served_entity_id", "por_dia", "dia_ini", "dia_fim"], uso,
              "workspace_id STRING, served_entity_id STRING, por_dia INT, dia_ini INT, dia_fim INT")
    # Requisições em horário comercial (9h-18h, seg-sex), como num endpoint usado por aplicação interna.
    d.select("endpoint_usage", f"""SELECT u.workspace_id, '{ACCT}' AS account_id, CAST(NULL AS STRING) AS client_request_id,
       md5(concat_ws('|', u.served_entity_id, d.dia, k.k)) AS databricks_request_id, '{SP_ETL}' AS requester, 200 AS status_code,
       timestampadd(SECOND, 32400 + CAST(k.k * 32400 / u.por_dia AS INT), CAST(date_sub(current_date(), d.dia) AS TIMESTAMP)) AS request_time,
       CAST(120 AS BIGINT) AS input_token_count, CAST(40 AS BIGINT) AS output_token_count, CAST(NULL AS BIGINT) AS input_character_count,
       CAST(NULL AS BIGINT) AS output_character_count, cast(map() AS map<string,string>) AS usage_context, false AS request_streaming,
       u.served_entity_id
FROM {d.t('_d_uso')} u
LATERAL VIEW explode(sequence(1, {dias})) d AS dia
LATERAL VIEW explode(sequence(0, u.por_dia - 1)) k AS k
WHERE d.dia BETWEEN u.dia_ini AND u.dia_fim AND dayofweek(date_sub(current_date(), d.dia)) NOT IN (1, 7)""")
    qs = [[lit(x["ws"]), lit(x["id"]), lit(int(x["consultas_dia"])), lit(float(x.get("p50_s", 5))), lit(float(x.get("pct_fila", 0))),
           lit(float(x.get("pct_spill", 0)))] for x in p["warehouses"] if x.get("consultas_dia")]
    d.valores("_d_consultas", ["workspace_id", "warehouse_id", "por_dia", "p50_s", "pct_fila", "pct_spill"], qs,
              "workspace_id STRING, warehouse_id STRING, por_dia INT, p50_s DOUBLE, pct_fila DOUBLE, pct_spill DOUBLE")
    usuarios = "array(" + ", ".join(lit(u) for u in p["usuarios_ficticios"]) + ")"
    # Consultas em dias úteis das 8h às 20h; duração de 0,4 a 1,6 × p50; fila e spill na fração pedida.
    d.select("query_history", f"""WITH b AS (
  SELECT q.*, d.dia, k.k, abs(xxhash64(q.warehouse_id, d.dia, k.k)) AS h
  FROM {d.t('_d_consultas')} q
  LATERAL VIEW explode(sequence(1, {dias})) d AS dia
  LATERAL VIEW explode(sequence(0, q.por_dia - 1)) k AS k
  WHERE dayofweek(date_sub(current_date(), d.dia)) NOT IN (1, 7)
)
SELECT '{ACCT}' AS account_id, workspace_id, md5(concat_ws('|', warehouse_id, dia, k)) AS statement_id,
       element_at({usuarios}, CAST(1 + pmod(h, size({usuarios})) AS INT)) AS executed_by, CAST(NULL AS STRING) AS executed_as,
       'SELECT loja, sum(valor) FROM aurora_prod.gold.vendas_diarias GROUP BY loja' AS statement_text, 'SELECT' AS statement_type,
       'FINISHED' AS execution_status, named_struct('type', 'WAREHOUSE', 'cluster_id', CAST(NULL AS STRING), 'warehouse_id', warehouse_id) AS compute,
       timestampadd(SECOND, 28800 + CAST(k * 43200 / por_dia AS INT), CAST(date_sub(current_date(), dia) AS TIMESTAMP)) AS start_time,
       CAST(p50_s * 1000 * (0.4 + pmod(h, 121) / 100.0) AS BIGINT) AS total_duration_ms,
       CAST(p50_s * 4000 * (0.4 + pmod(h, 121) / 100.0) AS BIGINT) AS total_task_duration_ms,
       CAST(CASE WHEN pmod(h, 10007) < pct_fila * 100.07 THEN 2000 + pmod(h, 8000) ELSE 0 END AS BIGINT) AS waiting_at_capacity_duration_ms,
       CAST(CASE WHEN pmod(h, 10009) < pct_spill * 100.09 THEN 536870912 ELSE 0 END AS BIGINT) AS spilled_local_bytes,
       CAST(100000000 AS BIGINT) AS read_bytes, 'Databricks SQL' AS client_application
FROM b""")
    return consumo


def fatos(d: Destino, p: dict) -> None:
    dias = int(p["dias_historico"])
    usuarios = "array(" + ", ".join(lit(u) for u in p["usuarios_ficticios"]) + ")"
    d.select("job_run_timeline", f"""WITH base AS (
  SELECT s.*, d.dia, k.k,
         CASE WHEN s.continuo THEN 1440.0
              WHEN pmod(abs(xxhash64(coalesce(s.job_id, s.run_name), d.dia, k.k, 'longa')), 100) < s.pct_longas THEN s.duracao_longa_min
              ELSE s.duracao_min END AS dur,
         timestampadd(MINUTE, s.offset_min + CAST(k.k * (1440.0 / s.execucoes_dia) AS INT),
                      CAST(date_sub(current_date(), d.dia) AS TIMESTAMP)) AS ini,
         d.dia > s.falha_ha_dias AND pmod(abs(xxhash64(coalesce(s.job_id, s.run_name), d.dia, k.k, 'r')), 100) < s.sucesso_pct AS ok
  FROM {d.t('_d_sched')} s
  LATERAL VIEW explode(sequence(1, {dias})) d AS dia
  LATERAL VIEW explode(sequence(0, s.execucoes_dia - 1)) k AS k
  WHERE d.dia > s.pausado_ha_dias
)
SELECT '{ACCT}' AS account_id, workspace_id,
       CASE WHEN run_type = 'SUBMIT_RUN' THEN CAST(9200000000000 + pmod(abs(xxhash64(run_name, dia, k)), 100000000) AS STRING)
            ELSE job_id END AS job_id,
       CAST(100000000000000 + pmod(abs(xxhash64(coalesce(job_id, run_name), dia, k)), 800000000000000) AS STRING) AS run_id,
       ini AS period_start_time, timestampadd(SECOND, CAST(dur * 60 AS INT), ini) AS period_end_time,
       trigger_type, CASE WHEN ok THEN 'SUCCEEDED' ELSE 'FAILED' END AS result_state, run_type,
       CASE WHEN run_type = 'SUBMIT_RUN' THEN concat(run_name, '__', date_format(ini, 'yyyy-MM-dd')) ELSE run_name END AS run_name,
       CASE WHEN cluster_kind = 'ap' THEN array(cluster_id)
            WHEN cluster_kind = 'job' THEN array(concat('job-', job_id, '-', dia, '-', k))
            ELSE CAST(array() AS array<string>) END AS compute_ids,
       CASE WHEN ok THEN 'SUCCESS' ELSE 'RUN_EXECUTION_ERROR' END AS termination_code
FROM base""")
    d.select("clusters", f"""SELECT * FROM {d.t('_d_clusters')}
UNION ALL
SELECT '{ACCT}', r.workspace_id, cid, concat('job-', r.job_id, '-run'), '{SP_ETL}', r.period_start_time, r.period_end_time,
       s.node_type, s.node_type, CAST(s.workers AS BIGINT), CAST(NULL AS BIGINT), CAST(NULL AS BIGINT), CAST(0 AS BIGINT),
       cast(map() AS map<string,string>), 'JOB', '15.4.x-scala2.12', r.period_start_time, CAST(r.period_start_time AS DATE),
       'SINGLE_USER', CAST(NULL AS STRING),
       named_struct('use_preemptible_executors', false, 'availability', s.availability, 'local_ssd_count', CAST(0 AS BIGINT)),
       CAST(NULL AS STRING), {AWS_NULO}, {AZURE_NULO}
FROM {d.t('job_run_timeline')} r JOIN {d.t('_d_sched')} s ON s.job_id = r.job_id AND s.cluster_kind = 'job'
LATERAL VIEW explode(r.compute_ids) c AS cid""")
    d.select("job_task_run_timeline", f"""SELECT account_id, workspace_id, job_id, concat(run_id, '1') AS run_id, period_start_time, period_end_time, 'main' AS task_key,
       compute_ids, result_state, run_id AS job_run_id, run_id AS parent_run_id, termination_code
FROM {d.t('job_run_timeline')}""")
    d.select("billing_usage", f"""SELECT '{ACCT}' AS account_id, c.workspace_id,
       md5(concat_ws('|', c.workspace_id, c.sku_name, coalesce(c.cluster_id, c.job_id, c.warehouse_id, c.dlt_pipeline_id, c.endpoint_id,
                     c.project_id, c.catalog_id, c.produto), coalesce(c.dia_ini, 0), d.dia)) AS record_id,
       c.sku_name, '{p['cloud']}' AS cloud,
       CAST(date_sub(current_date(), d.dia) AS TIMESTAMP) AS usage_start_time,
       CAST(date_sub(current_date(), d.dia - 1) AS TIMESTAMP) AS usage_end_time,
       date_sub(current_date(), d.dia) AS usage_date,
       map_filter(map('area', c.area, 'les_demo', c.demo), (k, v) -> v IS NOT NULL) AS custom_tags,
       'DBU' AS usage_unit,
       CAST(c.dbu_dia * (0.9 + pmod(abs(xxhash64(c.sku_name, c.cluster_id, c.job_id, d.dia)), 21) / 100.0) AS DECIMAL(38,18)) AS usage_quantity,
       named_struct('cluster_id', c.cluster_id, 'job_id', c.job_id, 'warehouse_id', c.warehouse_id, 'instance_pool_id', CAST(NULL AS STRING),
                    'node_type', c.node_type, 'job_run_id', CAST(NULL AS STRING), 'notebook_id', CAST(NULL AS STRING),
                    'dlt_pipeline_id', c.dlt_pipeline_id, 'run_name', CAST(NULL AS STRING), 'job_name', CAST(NULL AS STRING),
                    'catalog_id', c.catalog_id, 'budget_policy_id', c.budget_policy_id,
                    'dlt_update_id', CASE WHEN c.dlt_pipeline_id IS NOT NULL THEN concat(c.dlt_pipeline_id, '-u', d.dia) END,
                    'endpoint_id', c.endpoint_id, 'endpoint_name', c.endpoint_name, 'project_id', c.project_id,
                    'database_instance_id', CAST(NULL AS STRING), 'app_id', CAST(NULL AS STRING), 'app_name', CAST(NULL AS STRING)) AS usage_metadata,
       named_struct('run_as', c.run_as) AS identity_metadata, 'ORIGINAL' AS record_type, c.produto AS billing_origin_product,
       named_struct('is_serverless', c.serverless, 'is_photon', false, 'performance_target', c.performance_target,
                    'serving_type', c.serving_type, 'model_serving', named_struct('offering_type', c.offering_type),
                    'lakebase', named_struct('compute_type', c.lakebase_compute_type)) AS product_features,
       'COMPUTE_TIME' AS usage_type
FROM {d.t('_d_consumo')} c
LATERAL VIEW explode(sequence(1, {dias})) d AS dia
WHERE NOT (c.comercial AND dayofweek(date_sub(current_date(), d.dia)) IN (1, 7))
  AND d.dia BETWEEN coalesce(c.dia_ini, 1) AND coalesce(c.dia_fim, {dias})""")
    d.select("node_timeline", f"""SELECT '{ACCT}' AS account_id, n.workspace_id, n.cluster_id, concat(n.cluster_id, '-driver') AS instance_id,
       timestampadd(HOUR, h.h, CAST(date_sub(current_date(), d.dia) AS TIMESTAMP)) AS start_time,
       timestampadd(HOUR, h.h + 1, CAST(date_sub(current_date(), d.dia) AS TIMESTAMP)) AS end_time,
       true AS driver,
       CASE WHEN h.h >= n.ocupado_ini AND h.h < n.ocupado_fim
            THEN n.cpu + pmod(abs(xxhash64(n.cluster_id, d.dia, h.h)), 10) - 5 ELSE 1.2 END AS cpu_user_percent,
       0.5 AS cpu_system_percent, 0.1 AS cpu_wait_percent,
       CASE WHEN h.h >= n.ocupado_ini AND h.h < n.ocupado_fim THEN 55.0 ELSE 18.0 END AS mem_used_percent,
       n.node_type
FROM {d.t('_d_nos')} n
LATERAL VIEW explode(sequence(1, {dias})) d AS dia
LATERAL VIEW explode(sequence(0, 23)) h AS h
WHERE n.ligado = '24x7' OR (h.h >= 8 AND h.h < 20 AND dayofweek(date_sub(current_date(), d.dia)) NOT IN (1, 7))
UNION ALL
SELECT '{ACCT}', r.workspace_id, cid, concat(cid, '-driver'),
       timestampadd(SECOND, -CAST(s.partida_min * 60 AS INT), r.period_start_time), timestampadd(MINUTE, 1, r.period_end_time), true,
       s.cpu + pmod(abs(xxhash64(cid)), 10) - 5, 0.5, 0.1, 50.0, s.node_type
FROM {d.t('job_run_timeline')} r JOIN {d.t('_d_sched')} s ON s.job_id = r.job_id AND s.cluster_kind = 'job'
LATERAL VIEW explode(r.compute_ids) c AS cid""")
    d.select("table_lineage", f"""WITH ev AS (
  SELECT l.*, d.dia, k.k,
         timestampadd(SECOND, CAST(l.ini_s + k.k * (l.janela_s * 1.0 / l.por_dia) + pmod(abs(xxhash64(l.tabela, l.entidade_id, d.dia, k.k)), 60) AS INT),
                      CAST(date_sub(current_date(), d.dia) AS TIMESTAMP)) AS ts,
         CASE WHEN l.entidade_tipo IN ('DASHBOARD_V3', 'GENIE', 'DBSQL_QUERY', 'NOTEBOOK') AND l.evento = 'leitura' AND l.leitores > 1
              THEN concat(l.entidade_id, '-', pmod(k.k, l.leitores)) ELSE l.entidade_id END AS ent
  FROM {d.t('_d_lin')} l
  LATERAL VIEW explode(sequence(1, {dias})) d AS dia
  LATERAL VIEW explode(sequence(0, l.por_dia - 1)) k AS k
)
SELECT '{ACCT}' AS account_id, 'les-demo-metastore' AS metastore_id, workspace_id,
       entidade_tipo AS entity_type, ent AS entity_id, CAST(NULL AS STRING) AS entity_run_id,
       CASE WHEN evento = 'leitura' THEN tabela END AS source_table_full_name,
       CASE WHEN evento = 'leitura' THEN split(tabela, '[.]')[0] END AS source_table_catalog,
       CASE WHEN evento = 'leitura' THEN split(tabela, '[.]')[1] END AS source_table_schema,
       CASE WHEN evento = 'leitura' THEN split(tabela, '[.]')[2] END AS source_table_name,
       CAST(NULL AS STRING) AS source_path, CASE WHEN evento = 'leitura' THEN 'TABLE' END AS source_type,
       CASE WHEN evento = 'escrita' THEN tabela END AS target_table_full_name,
       CASE WHEN evento = 'escrita' THEN split(tabela, '[.]')[0] END AS target_table_catalog,
       CASE WHEN evento = 'escrita' THEN split(tabela, '[.]')[1] END AS target_table_schema,
       CASE WHEN evento = 'escrita' THEN split(tabela, '[.]')[2] END AS target_table_name,
       CAST(NULL AS STRING) AS target_path, CASE WHEN evento = 'escrita' THEN 'TABLE' END AS target_type,
       CASE WHEN entidade_tipo IN ('JOB', 'PIPELINE') THEN '{SP_ETL}'
            ELSE element_at({usuarios}, CAST(1 + pmod(abs(xxhash64(tabela, dia, k)), size({usuarios})) AS INT)) END AS created_by,
       ts AS event_time, CAST(ts AS DATE) AS event_date,
       md5(concat_ws('|', tabela, evento, ent, dia, k)) AS record_id, md5(concat_ws('|', tabela, evento, ent, dia, k)) AS event_id,
       CAST(NULL AS STRING) AS statement_id,
       named_struct(
         'job_info', CASE WHEN entidade_tipo = 'JOB' THEN named_struct('job_id', ent, 'job_run_id', CAST(NULL AS STRING)) END,
         'dashboard_id', CASE WHEN entidade_tipo = 'DASHBOARD_V3' THEN ent END,
         'legacy_dashboard_id', CAST(NULL AS STRING),
         'notebook_id', CASE WHEN entidade_tipo = 'NOTEBOOK' THEN ent END,
         'sql_query_id', CASE WHEN entidade_tipo = 'DBSQL_QUERY' THEN ent END,
         'dlt_pipeline_info', CASE WHEN entidade_tipo = 'PIPELINE' THEN named_struct('dlt_pipeline_id', ent, 'dlt_update_id', CAST(NULL AS STRING)) END,
         'genie_space_id', CASE WHEN entidade_tipo = 'GENIE' THEN ent END,
         'alert_id', CAST(NULL AS STRING), 'app_id', CAST(NULL AS STRING)) AS entity_metadata,
       true AS direct_access
FROM ev""")


def gerar(d: Destino, p: dict, cfg: dict) -> None:
    dims(d, p)
    auxiliares(d, p)
    catalogo(d, p, cfg)
    fatos(d, p)


def carregar_preset(cfg: dict, preset: str | None = None) -> tuple[str, dict]:
    preset = preset or cfg.get("preset_demo") or "varejo-streaming-pesado"
    with open(os.path.join(ROOT, "demo", "presets", f"{preset}.yaml"), encoding="utf-8") as f:
        return preset, yaml.safe_load(f)


def main() -> int:
    from comum import Sql, client, load_cfg, ok, warn  # noqa: E402

    ap = argparse.ArgumentParser()
    ap.add_argument("--profile")
    ap.add_argument("--preset", default=None)
    a = ap.parse_args()
    cfg = load_cfg()
    if cfg["modo"] != "demo":
        warn("o gerador só roda em modo demo")
        return 1
    preset, p = carregar_preset(cfg, a.preset)
    with open(os.path.join(ROOT, "demo", "estado_demo.json"), encoding="utf-8") as f:
        estado = json.load(f)
    p = resolve(p, estado)
    w = client(a.profile)
    sql = Sql(w, cfg["warehouse_id"])
    S = f"`{cfg['catalogo_app']}`.`{cfg['schema_sintetico']}`"
    t0 = time.time()
    sql(f"CREATE SCHEMA IF NOT EXISTS {S} COMMENT 'Lakehouse Efficiency Studio: dados sintéticos do demo (preset {preset})'")
    d = Destino(sql, S)
    dims(d, p)
    ok("dimensões: workspaces, preços, clusters, jobs, pipelines")
    auxiliares(d, p)
    ok("tabelas auxiliares do gerador, serving, Lakebase e histórico de consultas")
    catalogo(d, p, cfg)
    ok("warehouses, pools, tarefas, information_schema, métricas de storage, PO e audit")
    fatos(d, p)
    ok("fatos: execuções, tarefas, billing, node timeline e linhagem")
    for t in ("billing_usage", "job_run_timeline", "table_lineage", "node_timeline", "query_history", "endpoint_usage", "served_entities"):
        n = sql(f"SELECT count(*) AS n FROM {S}.{t}")[0]["n"]
        ok(f"{t}: {n} linhas")
    ok(f"preset {preset} gerado em {time.time() - t0:.0f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
