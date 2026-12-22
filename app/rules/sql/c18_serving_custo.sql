-- C18: custo de Model Serving de capacidade reservada por endpoint (provisioned throughput, modelo
-- próprio em CPU/GPU, feature serving). Pay-per-token e batch ficam fora: não cobram parado.
WITH {{ custo }}
SELECT workspace_id, usage_metadata.endpoint_id AS endpoint_id, max(usage_metadata.endpoint_name) AS endpoint_name,
       max(product_features.serving_type) AS serving_type, max(product_features.model_serving.offering_type) AS offering_type,
       count(DISTINCT usage_date) AS dias_com_custo, round(sum(custo_lista_usd), 2) AS custo_usd
FROM custo
WHERE billing_origin_product = 'MODEL_SERVING' AND usage_metadata.endpoint_id IS NOT NULL
  AND (product_features.model_serving.offering_type = 'PROVISIONED_THROUGHPUT'
       OR product_features.serving_type IN ('MODEL', 'GPU_MODEL', 'FEATURE'))
  AND coalesce(product_features.model_serving.offering_type, '') <> 'BATCH_INFERENCE'
GROUP BY ALL
HAVING sum(custo_lista_usd) >= :custo_minimo_usd
ORDER BY custo_usd DESC
