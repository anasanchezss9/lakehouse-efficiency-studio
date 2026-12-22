-- C10: gasto sem a tag de chargeback (chave configurável), por recurso.
WITH {{ custo }},
rec AS (
  SELECT workspace_id,
         CASE WHEN usage_metadata.job_id          IS NOT NULL THEN 'job'
              WHEN usage_metadata.dlt_pipeline_id IS NOT NULL THEN 'pipeline'
              WHEN usage_metadata.warehouse_id    IS NOT NULL THEN 'warehouse'
              WHEN usage_metadata.cluster_id      IS NOT NULL THEN 'cluster'
              ELSE 'outro' END                                              AS tipo,
         coalesce(usage_metadata.job_id, usage_metadata.dlt_pipeline_id,
                  usage_metadata.warehouse_id, usage_metadata.cluster_id)   AS recurso,
         billing_origin_product,
         custom_tags[:tag_chave] IS NULL                                    AS sem_tag,
         custo_lista_usd
  FROM custo
),
jn AS (
  SELECT workspace_id, job_id AS recurso, name, deployment.kind AS deployment_kind
  FROM {{ s.jobs }}
  WHERE array_contains(split(:workspaces, ','), workspace_id)
  QUALIFY row_number() OVER (PARTITION BY workspace_id, job_id ORDER BY change_time DESC) = 1
),
cn AS (
  SELECT workspace_id, cluster_id AS recurso, cluster_name AS name, cluster_source
  FROM {{ s.clusters }}
  WHERE array_contains(split(:workspaces, ','), workspace_id)
  QUALIFY row_number() OVER (PARTITION BY workspace_id, cluster_id ORDER BY change_time DESC) = 1
)
SELECT r.workspace_id, r.tipo, r.recurso, r.sem_tag,
       first(coalesce(jn.name, cn.name))       AS nome,
       first(jn.deployment_kind)               AS deployment_kind,
       first(cn.cluster_source)                AS cluster_source,
       first(r.billing_origin_product)         AS produto,
       round(sum(r.custo_lista_usd), 2)        AS custo_usd
FROM rec r
LEFT JOIN jn ON r.tipo = 'job'     AND jn.workspace_id = r.workspace_id AND jn.recurso = r.recurso
LEFT JOIN cn ON r.tipo = 'cluster' AND cn.workspace_id = r.workspace_id AND cn.recurso = r.recurso
GROUP BY r.workspace_id, r.tipo, r.recurso, r.sem_tag
