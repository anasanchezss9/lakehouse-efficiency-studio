-- C42 (drill-down): recursos que mais cresceram em cada dia da janela recente, por workspace e produto,
-- contra a média diária do mesmo recurso na base. O Python fica só com os dias de pico do C42.
WITH {{ custo }},
r AS (
  SELECT workspace_id, billing_origin_product AS produto, usage_date,
         coalesce(usage_metadata.job_id, usage_metadata.cluster_id, usage_metadata.warehouse_id, usage_metadata.dlt_pipeline_id,
                  usage_metadata.endpoint_id, usage_metadata.app_id, usage_metadata.project_id, usage_metadata.catalog_id,
                  '(sem recurso)') AS recurso_id,
         max(coalesce(usage_metadata.job_name, usage_metadata.endpoint_name, usage_metadata.app_name)) AS recurso_nome,
         sum(custo_lista_usd) AS custo_usd
  FROM custo WHERE usage_date < current_date() GROUP BY ALL
),
b AS (
  SELECT workspace_id, produto, recurso_id, sum(custo_usd) / greatest(datediff(date_sub(current_date(), :janela),
         date_sub(current_date(), :dias)), 1) AS media_usd
  FROM r WHERE usage_date < date_sub(current_date(), :janela) GROUP BY ALL
)
SELECT r.workspace_id, r.produto, r.usage_date, r.recurso_id, r.recurso_nome, round(r.custo_usd, 2) AS custo_dia_usd,
       round(coalesce(b.media_usd, 0), 2) AS media_base_usd, round(r.custo_usd - coalesce(b.media_usd, 0), 2) AS crescimento_usd
FROM r LEFT JOIN b ON b.workspace_id = r.workspace_id AND b.produto = r.produto AND b.recurso_id = r.recurso_id
WHERE r.usage_date >= date_sub(current_date(), :janela) AND r.custo_usd - coalesce(b.media_usd, 0) >= 1
QUALIFY row_number() OVER (PARTITION BY r.workspace_id, r.produto, r.usage_date ORDER BY r.custo_usd - coalesce(b.media_usd, 0) DESC) <= 5
