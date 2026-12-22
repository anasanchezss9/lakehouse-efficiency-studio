-- C44: dimensionamento de warehouse pelo query.history. Superdimensionado: sem fila, sem spill e
-- consultas curtas num tamanho Medium ou maior (descer um degrau). Subdimensionado: fila ou spill
-- recorrentes (subir max_clusters ou o tamanho; custo sobe, tempo cai). Completa o C05.
-- warehouse_size vem como X_SMALL, LARGE, 2X_SMALL (com sublinhado): o SQL normaliza.
WITH {{ custo }},
wh AS (
  SELECT workspace_id, warehouse_id, warehouse_name, warehouse_type, warehouse_size, min_clusters, max_clusters,
         auto_stop_minutes, tags, delete_time
  FROM {{ s.warehouses }}
  WHERE array_contains(split(:workspaces, ','), workspace_id)
  QUALIFY row_number() OVER (PARTITION BY workspace_id, warehouse_id ORDER BY change_time DESC) = 1
),
q AS (
  SELECT workspace_id, compute.warehouse_id AS warehouse_id, count(*) AS consultas,
         count(DISTINCT executed_by) AS usuarios,
         percentile(total_duration_ms, 0.95) / 1000 AS p95_duracao_s,
         percentile(coalesce(waiting_at_capacity_duration_ms, 0), 0.95) / 1000 AS p95_fila_s,
         avg(CASE WHEN coalesce(waiting_at_capacity_duration_ms, 0) > 1000 THEN 1 ELSE 0 END) AS frac_com_fila,
         avg(CASE WHEN coalesce(spilled_local_bytes, 0) > 0 THEN 1 ELSE 0 END) AS frac_com_spill,
         sum(coalesce(spilled_local_bytes, 0)) / power(1024, 3) AS spill_gb
  FROM {{ s.query_history }}
  WHERE start_time >= date_sub(current_date(), :dias) AND compute.type = 'WAREHOUSE'
    AND array_contains(split(:workspaces, ','), workspace_id)
    -- Comandos de metadados (SHOW, DESCRIBE, USE, SET) são instantâneos e puxariam o p95 para baixo: falso
    -- "superdimensionado" em warehouse de BI.
    AND upper(coalesce(statement_type, 'SELECT')) NOT IN ('SHOW', 'DESCRIBE', 'USE', 'SET', 'OTHER')
  GROUP BY ALL
),
cw AS (
  SELECT workspace_id, usage_metadata.warehouse_id AS warehouse_id, sum(custo_lista_usd) AS custo_usd
  FROM custo WHERE usage_metadata.warehouse_id IS NOT NULL GROUP BY ALL
)
SELECT * FROM (
SELECT w.workspace_id, w.warehouse_id, w.warehouse_name, w.warehouse_type, upper(replace(w.warehouse_size, '-', '_')) AS warehouse_size,
       w.min_clusters, w.max_clusters, w.tags,
       q.consultas, q.usuarios, round(q.p95_duracao_s, 1) AS p95_duracao_s, round(q.p95_fila_s, 1) AS p95_fila_s,
       round(100 * q.frac_com_fila, 1) AS pct_com_fila, round(100 * q.frac_com_spill, 2) AS pct_com_spill,
       round(q.spill_gb, 1) AS spill_gb, round(cw.custo_usd, 2) AS custo_usd,
       CASE WHEN q.frac_com_fila >= :frac_fila_alerta OR q.frac_com_spill >= :frac_spill_alerta THEN 'subdimensionado'
            WHEN upper(replace(w.warehouse_size, '-', '_')) NOT IN ('2X_SMALL', 'X_SMALL', 'SMALL') AND w.warehouse_type <> 'REAL_TIME'
                 AND q.frac_com_fila = 0
                 AND q.frac_com_spill = 0 AND q.p95_duracao_s <= :p95_curta_s THEN 'superdimensionado'
       END AS diagnostico
FROM wh w JOIN q ON q.workspace_id = w.workspace_id AND q.warehouse_id = w.warehouse_id
LEFT JOIN cw ON cw.workspace_id = w.workspace_id AND cw.warehouse_id = w.warehouse_id
WHERE w.delete_time IS NULL AND q.consultas >= :consultas_min AND coalesce(cw.custo_usd, 0) >= :custo_minimo_usd
) WHERE diagnostico IS NOT NULL
ORDER BY custo_usd DESC NULLS LAST
