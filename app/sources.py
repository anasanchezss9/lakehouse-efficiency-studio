"""
Camada de fontes (design, seção 5A.4).

As regras nunca leem system.* direto: leem views em <catalogo_app>.<schema_fontes> com o
mesmo nome lógico e as mesmas colunas. Em produção, a view é SELECT * sobre a system table;
em demo, sobre a tabela sintética do preset. O SELECT nas views é concedido só ao SP leitor.

CONTRATO lista as colunas que as regras usam; a aba Saúde e o instalador conferem que a
fonte real as tem, e um check vira "sem acesso" (em vez de erro) se faltar alguma.
"""

from __future__ import annotations

from typing import Any

# nome lógico -> system table
SYSTEM: dict[str, str] = {
    "billing_usage": "system.billing.usage",
    "list_prices": "system.billing.list_prices",
    "clusters": "system.compute.clusters",
    "node_timeline": "system.compute.node_timeline",
    "warehouses": "system.compute.warehouses",
    "jobs": "system.lakeflow.jobs",
    "job_tasks": "system.lakeflow.job_tasks",
    "job_run_timeline": "system.lakeflow.job_run_timeline",
    "job_task_run_timeline": "system.lakeflow.job_task_run_timeline",
    "pipelines": "system.lakeflow.pipelines",
    "pipeline_update_timeline": "system.lakeflow.pipeline_update_timeline",
    "table_lineage": "system.access.table_lineage",
    "audit": "system.access.audit",
    "workspaces_latest": "system.access.workspaces_latest",
    "query_history": "system.query.history",
    "warehouse_events": "system.compute.warehouse_events",
    "instance_pools": "system.compute.instance_pools",
    "node_types": "system.compute.node_types",
    "table_metrics_history": "system.storage.table_metrics_history",
    "predictive_optimization_operations_history": "system.storage.predictive_optimization_operations_history",
    "information_schema_tables": "system.information_schema.tables",
    "information_schema_columns": "system.information_schema.columns",
    "account_prices": "system.billing.account_prices",
    "cloud_infra_cost": "system.billing.cloud_infra_cost",
    "served_entities": "system.serving.served_entities",
    "endpoint_usage": "system.serving.endpoint_usage",
}

CONTRATO: dict[str, list[str]] = {
    "billing_usage": ["workspace_id", "sku_name", "cloud", "usage_unit", "usage_date", "usage_start_time", "usage_end_time",
                      "usage_quantity", "custom_tags", "usage_metadata", "billing_origin_product",
                      "product_features", "identity_metadata"],
    "list_prices": ["sku_name", "cloud", "usage_unit", "currency_code", "price_start_time", "price_end_time", "pricing"],
    "clusters": ["workspace_id", "cluster_id", "cluster_name", "owned_by", "cluster_source", "auto_termination_minutes",
                 "worker_node_type", "dbr_version", "tags", "delete_time", "change_time", "worker_instance_pool_id"],
    "node_timeline": ["workspace_id", "cluster_id", "start_time", "end_time", "driver", "cpu_user_percent",
                      "cpu_system_percent"],
    "jobs": ["workspace_id", "job_id", "name", "tags", "trigger_type", "paused", "deployment", "creator_user_name",
             "run_as_user_name", "change_time", "delete_time", "timeout_seconds", "health_rules"],
    "job_run_timeline": ["workspace_id", "job_id", "run_id", "period_start_time", "period_end_time", "result_state",
                         "run_type", "run_name", "termination_code", "trigger_type"],
    "job_task_run_timeline": ["workspace_id", "job_id", "run_id", "job_run_id", "period_start_time",
                              "period_end_time", "compute_ids", "result_state"],
    "pipelines": ["workspace_id", "pipeline_id", "name", "settings", "change_time", "delete_time"],
    "table_lineage": ["workspace_id", "source_table_full_name", "target_table_full_name", "entity_type",
                      "entity_metadata", "entity_run_id", "created_by", "event_time", "event_date", "event_id", "direct_access",
                      "statement_id"],
    "workspaces_latest": ["workspace_id", "workspace_name", "workspace_url", "status"],
    "warehouses": ["workspace_id", "warehouse_id", "warehouse_name", "warehouse_type", "warehouse_size", "auto_stop_minutes",
                   "min_clusters", "max_clusters", "tags", "change_time", "delete_time"],
    "audit": ["workspace_id", "event_date", "event_time", "service_name", "action_name", "request_params", "user_identity",
              "response"],
    "information_schema_tables": ["table_catalog", "table_schema", "table_name", "table_type", "table_owner", "last_altered",
                                  "data_source_format"],
    "table_metrics_history": ["snapshot_date", "catalog_name", "schema_name", "table_name", "table_type", "table_owner",
                              "active_bytes", "active_files", "time_travel_bytes", "vacuumable_bytes"],
    "predictive_optimization_operations_history": ["catalog_name", "schema_name", "table_name", "operation_type",
                                                   "operation_status", "start_time", "usage_quantity"],
    "instance_pools": ["workspace_id", "instance_pool_id", "instance_pool_name", "node_type", "min_idle_instances",
                       "idle_instance_autotermination_minutes", "max_capacity", "change_time", "delete_time"],
    "job_tasks": ["workspace_id", "job_id", "task_key", "depends_on_keys", "change_time", "delete_time", "timeout_seconds"],
    "information_schema_columns": ["table_catalog", "table_schema", "table_name", "column_name", "partition_index"],
    "account_prices": ["sku_name", "cloud", "usage_unit", "currency_code", "price_start_time", "price_end_time", "pricing"],
    "cloud_infra_cost": ["workspace_id", "usage_date", "cost", "currency_code", "usage_metadata"],
    "query_history": ["workspace_id", "compute", "start_time", "total_duration_ms", "waiting_at_capacity_duration_ms",
                      "spilled_local_bytes", "executed_by", "statement_id", "client_application", "statement_type"],
    # Model Serving (C18/C40). endpoint_usage só registra requisições de endpoints com usage tracking
    # ligado: sem linhas, o check sai com confiança baixa. Se a conta não tiver as tabelas, C18/C40
    # rodam só com o billing (consultas opcionais).
    "served_entities": ["workspace_id", "endpoint_id", "endpoint_name", "served_entity_id", "entity_type",
                        "custom_model_config", "foundation_model_config", "change_time", "endpoint_delete_time"],
    "endpoint_usage": ["workspace_id", "served_entity_id", "request_time"],
}

# Fontes que o preset de demo gera (as demais ficam "sem acesso" no demo).
DEMO_GERADAS = list(CONTRATO.keys())
# Fontes reais lidas fora dos checks: no demo, também viram views reais (hoje todas estão no contrato).
EXTRAS_REAL: list[str] = []


def schema_de(cfg: dict, origem: str) -> str:
    """Schema das views de uma origem. Em produção só existe a real (schema_fontes); em demo,
    schema_fontes tem as views sobre os sintéticos e schema_fontes_real as views sobre system.*."""
    if cfg["modo"] == "producao" or origem == "sintetico":
        return cfg["schema_fontes"]
    return cfg["schema_fontes_real"]


def origens(cfg: dict, fonte: str | None = None) -> list[str]:
    fonte = fonte or cfg["fonte_dados"]
    if cfg["modo"] == "producao":
        return ["real"]
    return ["sintetico", "real"] if fonte == "misto" else [fonte]


class Sources:
    """Resolve o nome lógico para a view da camada de fontes da origem pedida."""

    def __init__(self, cfg: dict, origem: str = "sintetico"):
        self.cat = cfg["catalogo_app"]
        self.sch = schema_de(cfg, origem if cfg["modo"] == "demo" else "real")

    def __getattr__(self, name: str) -> str:
        if name not in SYSTEM:
            raise AttributeError(name)
        return f"`{self.cat}`.`{self.sch}`.`{name}`"

    def as_dict(self) -> dict[str, str]:
        return {k: getattr(self, k) for k in SYSTEM}


def view_ddl(cfg: dict, name: str, origem: str = "sintetico", leitores: list[str] | None = None) -> str:
    """DDL da view de fontes. Views sobre system.* leem com os privilégios do dono; com `leitores`,
    a view só devolve linhas para essas identidades (SP leitor e instalador), o que mantém a regra
    "só o SP leitor lê" mesmo se o catálogo herdar SELECT amplo (ex.: account users).
    WITH SCHEMA EVOLUTION: a Databricks acrescenta campos às system tables (em 09/12/2026, ao usage_metadata do
    billing.usage); no modo padrão (COMPENSATION) a view deixa de ler e todos os checks de custo falham."""
    real = cfg["modo"] == "producao" or origem == "real"
    target = SYSTEM[name] if real else f"`{cfg['catalogo_app']}`.`{cfg['schema_sintetico']}`.`{name}`"
    filtro = ""
    if real and leitores:
        filtro = " WHERE current_user() IN (" + ", ".join("'" + x.replace("'", "") + "'" for x in leitores) + ")"
    sch = schema_de(cfg, "real" if real else "sintetico")
    return (f"CREATE OR REPLACE VIEW `{cfg['catalogo_app']}`.`{sch}`.`{name}` WITH SCHEMA EVOLUTION "
            f"COMMENT 'Lakehouse Efficiency Studio: fonte {name} ({'real' if real else 'sintetico'})' "
            f"AS SELECT * FROM {target}{filtro}")


def missing_columns(described: list[dict[str, Any]], name: str) -> list[str]:
    have = {r.get("col_name") for r in described}
    return [c for c in CONTRATO.get(name, []) if c not in have]
