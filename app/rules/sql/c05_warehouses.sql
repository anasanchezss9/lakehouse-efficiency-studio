-- C05: warehouses com auto-stop alto ou classic que poderia ser serverless.
WITH {{ custo }},
wh AS (
  SELECT workspace_id, warehouse_id, warehouse_name, warehouse_type, warehouse_size, auto_stop_minutes,
         min_clusters, max_clusters, tags, delete_time
  FROM {{ s.warehouses }}
  WHERE array_contains(split(:workspaces, ','), workspace_id)
  QUALIFY row_number() OVER (PARTITION BY workspace_id, warehouse_id ORDER BY change_time DESC) = 1
),
cw AS (
  SELECT workspace_id, usage_metadata.warehouse_id AS warehouse_id, sum(custo_lista_usd) AS custo_usd
  FROM custo WHERE usage_metadata.warehouse_id IS NOT NULL GROUP BY ALL
)
SELECT w.*, round(cw.custo_usd, 2) AS custo_usd
FROM wh w LEFT JOIN cw ON cw.workspace_id = w.workspace_id AND cw.warehouse_id = w.warehouse_id
WHERE w.delete_time IS NULL
  AND (w.auto_stop_minutes > :auto_stop_max OR coalesce(w.auto_stop_minutes, 0) = 0 OR w.warehouse_type <> 'SERVERLESS')
