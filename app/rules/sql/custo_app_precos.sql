-- Warehouse do app (tamanho, tipo, auto-stop) e preços atuais por DBU dos SKUs de SQL serverless e de
-- compute serverless (Apps): lista e, quando houver, contrato. A projeção usa o SKU medido quando existir.
WITH wh AS (
  SELECT warehouse_id, warehouse_name, warehouse_type, warehouse_size, auto_stop_minutes, max_clusters
  FROM {{ s.warehouses }}
  WHERE warehouse_id = :warehouse
  QUALIFY row_number() OVER (PARTITION BY warehouse_id ORDER BY change_time DESC) = 1
),
p AS (
  SELECT lp.sku_name, lp.cloud, lp.pricing.effective_list.default AS preco_lista, ap.pricing.default AS preco_contrato
  FROM {{ s.list_prices }} lp
  LEFT JOIN {{ s.account_prices }} ap
    ON ap.sku_name = lp.sku_name AND ap.cloud = lp.cloud AND ap.usage_unit = lp.usage_unit
   AND ap.currency_code = 'USD' AND ap.price_end_time IS NULL
  WHERE lp.price_end_time IS NULL AND lp.currency_code = 'USD' AND lp.usage_unit = 'DBU'
    AND upper(lp.cloud) = upper(:cloud)
    AND (lp.sku_name LIKE '%SERVERLESS_SQL_COMPUTE%' OR lp.sku_name LIKE '%ALL_PURPOSE_SERVERLESS_COMPUTE%')
)
SELECT 'warehouse' AS tipo, warehouse_id AS chave, warehouse_name AS nome, warehouse_type AS sku_ou_tipo,
       warehouse_size AS tamanho, CAST(auto_stop_minutes AS DOUBLE) AS valor, CAST(max_clusters AS DOUBLE) AS valor2
FROM wh
UNION ALL
SELECT 'preco', sku_name, cloud, sku_name, NULL, preco_lista, preco_contrato FROM p
