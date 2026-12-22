-- C32: streamings em cluster all-purpose compartilhado, ligado quase o tempo todo e sem tarefas
-- de job. Os streams vêm de notebooks anexados ao cluster (audit) que escrevem tabelas com alta
-- frequência (linhagem) ou têm readStream/writeStream no código (audit verboso).
WITH {{ custo }},
ap AS (
  SELECT workspace_id, cluster_id, cluster_name, owned_by, worker_node_type, driver_node_type,
         coalesce(max_autoscale_workers, worker_count) AS workers_max, policy_id, dbr_version, tags
  FROM {{ s.clusters }}
  WHERE cluster_source IN ('UI', 'API')
    AND array_contains(split(:workspaces, ','), workspace_id)
  QUALIFY row_number() OVER (PARTITION BY workspace_id, cluster_id ORDER BY change_time DESC) = 1
      AND delete_time IS NULL
),
ligado AS (
  SELECT workspace_id, cluster_id,
         sum(timestampdiff(SECOND, start_time, end_time)) / 3600       AS horas_ligado,
         avg(cpu_user_percent + cpu_system_percent)                     AS cpu_media
  FROM {{ s.node_timeline }}
  WHERE driver AND start_time >= date_sub(current_date(), :dias)
    AND array_contains(split(:workspaces, ','), workspace_id)
  GROUP BY ALL
),
notebooks AS (
  SELECT workspace_id, request_params['clusterId'] AS cluster_id, request_params['notebookId'] AS notebook_id,
         max(CASE WHEN lower(request_params['commandText']) RLIKE 'readstream|writestream|awaittermination|trigger\\s*\\('
                  THEN 1 ELSE 0 END)                                    AS streaming_no_codigo
  FROM {{ s.audit }}
  WHERE service_name = 'notebook' AND action_name IN ('runCommand', 'attachNotebook')
    AND event_date >= date_sub(current_date(), :dias)
    AND array_contains(split(:workspaces, ','), workspace_id)
  GROUP BY ALL
),
escritas AS (
  SELECT workspace_id, entity_id AS notebook_id,
         count(DISTINCT target_table_full_name)                                         AS tabelas,
         count(DISTINCT event_id) / greatest(count(DISTINCT event_date), 1)            AS escritas_dia
  FROM {{ s.table_lineage }}
  WHERE entity_type = 'NOTEBOOK' AND target_table_full_name IS NOT NULL
    AND event_date >= date_sub(current_date(), :dias)
    AND array_contains(split(:workspaces, ','), workspace_id)
  GROUP BY ALL
),
streams AS (
  SELECT n.workspace_id, n.cluster_id,
         count(DISTINCT CASE WHEN n.streaming_no_codigo = 1 OR e.escritas_dia >= :escritas_dia_min
                             THEN n.notebook_id END)                    AS notebooks_streaming,
         sum(CASE WHEN n.streaming_no_codigo = 1 OR e.escritas_dia >= :escritas_dia_min
                  THEN e.tabelas END)                                   AS tabelas_streaming,
         slice(collect_set(CASE WHEN n.streaming_no_codigo = 1 OR e.escritas_dia >= :escritas_dia_min
                                THEN n.notebook_id END), 1, 10)         AS exemplos_notebooks
  FROM notebooks n
  LEFT JOIN escritas e ON e.workspace_id = n.workspace_id AND e.notebook_id = n.notebook_id
  GROUP BY ALL
),
tarefas_job AS (
  SELECT t.workspace_id, cid AS cluster_id,
         sum(timestampdiff(SECOND, t.period_start_time, t.period_end_time)) / 3600 AS horas_job
  FROM {{ s.job_task_run_timeline }} t LATERAL VIEW explode(t.compute_ids) c AS cid
  WHERE t.period_start_time >= date_sub(current_date(), :dias)
    AND array_contains(split(:workspaces, ','), t.workspace_id)
  GROUP BY ALL
),
custo_cluster AS (
  SELECT workspace_id, usage_metadata.cluster_id AS cluster_id,
         max_by(sku_name, usage_quantity) AS sku_name,
         sum(usage_quantity) AS dbu, sum(custo_lista_usd) AS custo_usd
  FROM custo
  WHERE sku_name ILIKE '%ALL_PURPOSE%'
  GROUP BY ALL
),
nuvem AS (
  SELECT workspace_id, max(cloud) AS cloud
  FROM {{ s.billing_usage }}
  WHERE usage_date >= date_sub(current_date(), 3) AND array_contains(split(:workspaces, ','), workspace_id)
  GROUP BY 1
),
preco AS (    -- preço de lista atual por SKU e cloud, para trocar ALL_PURPOSE por JOBS no mesmo plano
  SELECT cloud, sku_name, pricing.effective_list.default AS usd_dbu
  FROM {{ s.list_prices }}
  WHERE price_end_time IS NULL AND currency_code = 'USD' AND usage_unit = 'DBU'
)
SELECT a.workspace_id, a.cluster_id, a.cluster_name, a.owned_by, a.worker_node_type, a.driver_node_type, a.workers_max,
       a.policy_id, a.dbr_version, a.tags,
       round(l.horas_ligado, 1)                                            AS horas_ligado,
       round(l.horas_ligado / (24 * :dias), 2)                             AS fracao_ligado,
       round(l.cpu_media, 1)                                               AS cpu_media,
       s.notebooks_streaming, s.tabelas_streaming, s.exemplos_notebooks,
       round(coalesce(j.horas_job, 0), 1)                                  AS horas_job,
       cc.sku_name, round(cc.dbu, 1) AS dbu, round(cc.custo_usd, 2)        AS custo_dbu_usd,
       round(pa.usd_dbu, 3) AS usd_dbu_ap, round(pj.usd_dbu, 3)            AS usd_dbu_jobs,
       round(cc.dbu * (pa.usd_dbu - pj.usd_dbu), 2)                        AS economia_dbu_usd
FROM ap a
JOIN ligado l   ON l.workspace_id = a.workspace_id AND l.cluster_id = a.cluster_id
JOIN streams s  ON s.workspace_id = a.workspace_id AND s.cluster_id = a.cluster_id
LEFT JOIN tarefas_job j    ON j.workspace_id = a.workspace_id AND j.cluster_id = a.cluster_id
LEFT JOIN custo_cluster cc ON cc.workspace_id = a.workspace_id AND cc.cluster_id = a.cluster_id
LEFT JOIN nuvem n  ON n.workspace_id = a.workspace_id
LEFT JOIN preco pa ON pa.cloud = n.cloud AND pa.sku_name = cc.sku_name
LEFT JOIN preco pj ON pj.cloud = n.cloud AND pj.sku_name = replace(cc.sku_name, 'ALL_PURPOSE_COMPUTE', 'JOBS_COMPUTE')
WHERE s.notebooks_streaming >= :streams_min
  AND l.horas_ligado >= :fracao_ligado_min * 24 * :dias
  AND coalesce(j.horas_job, 0) < :fracao_job_max * l.horas_ligado
ORDER BY economia_dbu_usd DESC NULLS LAST
