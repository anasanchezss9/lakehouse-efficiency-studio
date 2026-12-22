-- C12: schemas com tabelas managed sem nenhuma operação de Predictive Optimization em 30 dias,
-- e tabelas externas (não suportam PO), agrupadas por schema. As fontes cobrem o metastore inteiro:
-- fica só o que passa do mínimo de GB, e os maiores schemas de cada tipo (:limite).
WITH ultimo AS (SELECT max(snapshot_date) AS d FROM {{ s.table_metrics_history }}),
managed AS (
  SELECT m.catalog_name, m.schema_name, count(*) AS tabelas, sum(m.active_bytes) AS bytes
  FROM {{ s.table_metrics_history }} m, ultimo u
  WHERE m.snapshot_date = u.d AND m.table_type IN ('MANAGED_TABLE', 'MANAGED')
    AND m.catalog_name NOT IN ('system', '__databricks_internal')
  GROUP BY ALL
),
com_po AS (
  SELECT DISTINCT catalog_name, schema_name FROM {{ s.predictive_optimization_operations_history }}
  WHERE start_time >= date_sub(current_date(), 30)
),
externas AS (
  SELECT table_catalog AS catalog_name, table_schema AS schema_name, count(*) AS tabelas, max(last_altered) AS ultima_alteracao
  FROM {{ s.information_schema_tables }}
  WHERE table_type = 'EXTERNAL' AND table_catalog NOT IN ('system', 'samples', '__databricks_internal')
  GROUP BY ALL
)
(SELECT 'managed_sem_po' AS tipo, m.catalog_name, m.schema_name, m.tabelas, round(m.bytes / power(1024, 3), 1) AS gb,
        CAST(NULL AS TIMESTAMP) AS ultima_alteracao
 FROM managed m LEFT ANTI JOIN com_po p ON p.catalog_name = m.catalog_name AND p.schema_name = m.schema_name
 WHERE m.bytes >= :gb_minimo * power(1024, 3)
 ORDER BY m.bytes DESC LIMIT :limite)
UNION ALL
(SELECT 'externas', catalog_name, schema_name, tabelas, NULL, ultima_alteracao FROM externas
 ORDER BY tabelas DESC LIMIT :limite)
