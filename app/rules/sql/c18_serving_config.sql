-- C18/C40: configuração de escala mínima de cada endpoint de serving (última versão de cada entidade servida).
-- min_concurrency ou min_provisioned_throughput > 0 não escala a zero. Opcional: sem as fontes de serving, o check
-- roda só com o billing e a confiança cai.
WITH se AS (
  SELECT workspace_id, endpoint_id, endpoint_name, served_entity_id, entity_type, endpoint_delete_time,
         coalesce(custom_model_config.min_concurrency, 0) AS min_concurrency, custom_model_config.compute_type AS compute_type,
         coalesce(foundation_model_config.min_provisioned_throughput, 0) AS min_pt
  FROM {{ s.served_entities }}
  WHERE array_contains(split(:workspaces, ','), workspace_id)
  QUALIFY row_number() OVER (PARTITION BY served_entity_id ORDER BY change_time DESC) = 1
)
SELECT workspace_id, endpoint_id, max(endpoint_name) AS endpoint_name, max(endpoint_delete_time) AS endpoint_delete_time,
       max(min_concurrency) AS min_concurrency, max(min_pt) AS min_pt, max(compute_type) AS compute_type,
       concat_ws(',', sort_array(collect_set(entity_type))) AS tipos, count(*) AS entidades
FROM se
GROUP BY ALL
