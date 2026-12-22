-- C40: recursos que não escalam a zero. Sinal genérico pelo billing: fração das horas do período com
-- cobrança do recurso (warehouse, serving de capacidade reservada, compute do Lakebase). Cada linha do billing
-- cobre a janela usage_start_time..usage_end_time; a hora conta uma vez mesmo com vários SKUs.
WITH u AS (
  SELECT u.workspace_id, u.billing_origin_product AS produto,
         CASE WHEN u.billing_origin_product = 'SQL' THEN 'warehouse'
              WHEN u.billing_origin_product = 'MODEL_SERVING' THEN 'serving' ELSE 'lakebase' END AS tipo,
         coalesce(u.usage_metadata.warehouse_id, u.usage_metadata.endpoint_id, u.usage_metadata.database_instance_id,
                  u.usage_metadata.project_id) AS recurso_id,
         u.usage_metadata.endpoint_name AS recurso_nome, u.usage_metadata.project_id AS projeto,
         u.product_features.lakebase.compute_type AS lakebase_compute_type,
         u.usage_start_time, u.usage_end_time,
         u.usage_quantity * lp.pricing.effective_list.default AS custo_lista_usd
  FROM {{ s.billing_usage }} u
  JOIN {{ s.list_prices }} lp
    ON u.sku_name = lp.sku_name AND u.cloud = lp.cloud AND u.usage_unit = lp.usage_unit AND lp.currency_code = 'USD'
   AND u.usage_end_time >= lp.price_start_time AND (lp.price_end_time IS NULL OR u.usage_end_time < lp.price_end_time)
  WHERE u.usage_date >= date_sub(current_date(), :dias) AND u.usage_date < current_date()
    AND array_contains(split(:workspaces, ','), u.workspace_id)
    AND u.billing_origin_product IN ('SQL', 'MODEL_SERVING', 'LAKEBASE', 'DATABASE')
    -- Todos os tipos de registro (ORIGINAL, RETRACTION, RESTATEMENT) entram no custo; as horas com custo contam só os
    -- registros positivos (abaixo).
    -- Lakebase: só compute (o storage cobra sempre e não é "ligado")
    AND (u.billing_origin_product NOT IN ('LAKEBASE', 'DATABASE') OR u.sku_name NOT LIKE '%STORAGE%')
    -- serving: só capacidade reservada (pay-per-token e batch não cobram parado)
    AND (u.billing_origin_product <> 'MODEL_SERVING'
         OR u.product_features.model_serving.offering_type = 'PROVISIONED_THROUGHPUT'
         OR u.product_features.serving_type IN ('MODEL', 'GPU_MODEL', 'FEATURE'))
    AND coalesce(u.product_features.model_serving.offering_type, '') <> 'BATCH_INFERENCE'
),
r AS (
  SELECT workspace_id, produto, tipo, recurso_id, max(recurso_nome) AS recurso_nome, max(projeto) AS projeto,
         max(CASE WHEN lakebase_compute_type LIKE '%ALWAYS_ON%' THEN 1 ELSE 0 END) AS lakebase_sempre_ligado,
         round(sum(custo_lista_usd), 2) AS custo_usd
  FROM u WHERE recurso_id IS NOT NULL GROUP BY ALL
),
h AS (
  SELECT workspace_id, recurso_id, count(DISTINCT hora) AS horas_com_custo
  FROM (SELECT workspace_id, recurso_id,
               explode(sequence(date_trunc('HOUR', usage_start_time),
                                date_trunc('HOUR', usage_end_time - INTERVAL 1 SECOND), INTERVAL 1 HOUR)) AS hora
        FROM u WHERE recurso_id IS NOT NULL AND custo_lista_usd > 0)
  WHERE hora >= date_sub(current_date(), :dias) AND hora < current_date()
  GROUP BY ALL
),
wh AS (
  SELECT workspace_id, warehouse_id, warehouse_name, warehouse_type, warehouse_size, min_clusters, max_clusters,
         auto_stop_minutes, tags, delete_time
  FROM {{ s.warehouses }}
  WHERE array_contains(split(:workspaces, ','), workspace_id)
  QUALIFY row_number() OVER (PARTITION BY workspace_id, warehouse_id ORDER BY change_time DESC) = 1
)
SELECT r.workspace_id, r.produto, r.tipo, r.recurso_id, coalesce(w.warehouse_name, r.recurso_nome) AS recurso_nome, r.projeto,
       r.lakebase_sempre_ligado = 1 AS lakebase_sempre_ligado,
       w.warehouse_type, w.warehouse_size, w.min_clusters, w.max_clusters, w.auto_stop_minutes, w.tags,
       h.horas_com_custo, :dias * 24 AS horas_periodo, round(h.horas_com_custo / (:dias * 24), 3) AS frac_horas, r.custo_usd
FROM r JOIN h ON h.workspace_id = r.workspace_id AND h.recurso_id = r.recurso_id
LEFT JOIN wh w ON r.tipo = 'warehouse' AND w.workspace_id = r.workspace_id AND w.warehouse_id = r.recurso_id
WHERE r.custo_usd >= :custo_minimo_usd AND w.delete_time IS NULL
  AND (h.horas_com_custo / (:dias * 24) >= :frac_horas OR coalesce(w.min_clusters, 1) > 1 OR r.lakebase_sempre_ligado = 1)
ORDER BY r.custo_usd DESC
