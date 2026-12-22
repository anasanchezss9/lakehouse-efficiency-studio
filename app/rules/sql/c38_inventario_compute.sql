-- C38: inventário de compute por cluster (tamanho, tipo de nó, policy, horas ligado, CPU e memória,
-- jobs que usam, custo de DBU no período). Informativo e exportável; responde "qual cluster cada
-- job usa e de que tamanho" sem extração manual.
WITH {{ custo }},
cl AS (
  SELECT workspace_id, cluster_id, cluster_name, cluster_source, owned_by, driver_node_type, worker_node_type,
         worker_count, min_autoscale_workers, max_autoscale_workers, auto_termination_minutes, dbr_version,
         data_security_mode, policy_id, tags
  FROM {{ s.clusters }}
  WHERE array_contains(split(:workspaces, ','), workspace_id)
  QUALIFY row_number() OVER (PARTITION BY workspace_id, cluster_id ORDER BY change_time DESC) = 1
),
uso AS (
  SELECT workspace_id, cluster_id,
         sum(CASE WHEN driver THEN timestampdiff(SECOND, start_time, end_time) END) / 3600 AS horas_ligado,
         round(avg(cpu_user_percent + cpu_system_percent), 1) AS cpu_media,
         round(percentile(cpu_user_percent + cpu_system_percent, 0.95), 1) AS cpu_p95,
         round(avg(mem_used_percent), 1) AS mem_media,
         count(DISTINCT CASE WHEN NOT driver THEN instance_id END) AS workers_vistos
  FROM {{ s.node_timeline }}
  WHERE start_time >= date_sub(current_date(), :dias) AND array_contains(split(:workspaces, ','), workspace_id)
  GROUP BY ALL
),
jobs AS (
  SELECT workspace_id, cid AS cluster_id, count(DISTINCT job_id) AS jobs, slice(collect_set(job_id), 1, 10) AS exemplos_jobs
  FROM (SELECT workspace_id, job_id, explode(compute_ids) AS cid FROM {{ s.job_task_run_timeline }}
        WHERE period_start_time >= date_sub(current_date(), :dias) AND array_contains(split(:workspaces, ','), workspace_id))
  GROUP BY ALL
),
cc AS (
  SELECT workspace_id, usage_metadata.cluster_id AS cluster_id, sum(custo_lista_usd) AS custo_usd
  FROM custo WHERE usage_metadata.cluster_id IS NOT NULL GROUP BY ALL
)
SELECT c.*, round(u.horas_ligado, 1) AS horas_ligado, u.cpu_media, u.cpu_p95, u.mem_media, u.workers_vistos,
       j.jobs, j.exemplos_jobs, round(cc.custo_usd, 2) AS custo_dbu_usd
FROM cl c
JOIN uso u ON u.workspace_id = c.workspace_id AND u.cluster_id = c.cluster_id
LEFT JOIN jobs j ON j.workspace_id = c.workspace_id AND j.cluster_id = c.cluster_id
LEFT JOIN cc ON cc.workspace_id = c.workspace_id AND cc.cluster_id = c.cluster_id
WHERE c.cluster_source <> 'JOB' OR cc.custo_usd >= :custo_minimo_job_usd
ORDER BY custo_dbu_usd DESC NULLS LAST
