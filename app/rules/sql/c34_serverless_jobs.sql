-- C34: jobs em job compute classic candidatos a serverless. A economia vem do tempo pago sem
-- tarefa (partida e ociosidade do job cluster) e da CPU baixa; jobs que precisam de rede privada
-- sem conectividade serverless configurada saem pela regex/tag da instalação. O node_timeline só
-- cobre o tempo com nós ligados (o provisionamento não aparece): a fração sem tarefa é piso.
WITH {{ custo }},
j AS (
  SELECT workspace_id, job_id, name, tags, deployment.kind AS deployment_kind
  FROM {{ s.jobs }}
  WHERE array_contains(split(:workspaces, ','), workspace_id)
  QUALIFY row_number() OVER (PARTITION BY workspace_id, job_id ORDER BY change_time DESC) = 1
      AND delete_time IS NULL
),
classic AS (
  SELECT workspace_id, usage_metadata.job_id AS job_id, sum(usage_quantity) AS dbu, sum(custo_lista_usd) AS custo_dbu_usd
  FROM custo
  WHERE billing_origin_product = 'JOBS' AND NOT coalesce(product_features.is_serverless, false)
    AND usage_metadata.job_id IS NOT NULL
  GROUP BY ALL
),
execs AS (
  SELECT workspace_id, job_id, count(DISTINCT run_id) AS execucoes
  FROM {{ s.job_run_timeline }}
  WHERE period_start_time >= date_sub(current_date(), :dias) AND run_type = 'JOB_RUN'
    AND array_contains(split(:workspaces, ','), workspace_id)
  GROUP BY ALL
),
tarefas AS (
  SELECT workspace_id, job_id, cid AS cluster_id,          -- vão entre a 1ª tarefa e a última no cluster
         timestampdiff(SECOND, min(period_start_time), max(period_end_time)) AS seg_tarefa
  FROM (SELECT workspace_id, job_id, period_start_time, period_end_time, explode(compute_ids) AS cid
        FROM {{ s.job_task_run_timeline }}
        WHERE period_start_time >= date_sub(current_date(), :dias)
          AND array_contains(split(:workspaces, ','), workspace_id))
  GROUP BY ALL
),
jc AS (
  SELECT workspace_id, cluster_id, max(worker_node_type) AS worker_node_type,
         max(coalesce(max_autoscale_workers, worker_count)) AS workers
  FROM {{ s.clusters }}
  WHERE cluster_source = 'JOB' AND array_contains(split(:workspaces, ','), workspace_id)
  GROUP BY ALL
),
nos AS (
  SELECT workspace_id, cluster_id,
         sum(CASE WHEN driver THEN timestampdiff(SECOND, start_time, end_time) END) AS seg_ligado,
         percentile(cpu_user_percent + cpu_system_percent, 0.5)                     AS cpu_p50
  FROM {{ s.node_timeline }}
  WHERE start_time >= date_sub(current_date(), :dias)
    AND array_contains(split(:workspaces, ','), workspace_id)
  GROUP BY ALL
),
uso AS (
  SELECT t.workspace_id, t.job_id, sum(t.seg_tarefa) AS seg_tarefa, sum(n.seg_ligado) AS seg_ligado,
         avg(n.cpu_p50) AS cpu_p50, max(jc.worker_node_type) AS worker_node_type, max(jc.workers) AS workers
  FROM tarefas t
  JOIN jc ON jc.workspace_id = t.workspace_id AND jc.cluster_id = t.cluster_id
  JOIN nos n ON n.workspace_id = t.workspace_id AND n.cluster_id = t.cluster_id
  GROUP BY ALL
)
SELECT c.workspace_id, c.job_id, j.name, j.tags, j.deployment_kind, e.execucoes,
       round(c.dbu, 1) AS dbu, round(c.custo_dbu_usd, 2) AS custo_dbu_usd,
       round(u.seg_ligado / 3600, 1) AS horas_cluster, round(u.seg_tarefa / 3600, 1) AS horas_tarefa,
       round(greatest(0, 1 - u.seg_tarefa / nullif(u.seg_ligado, 0)), 2) AS fracao_sem_tarefa,
       round(u.seg_ligado / nullif(e.execucoes, 0) / 60, 1) AS min_cluster_por_execucao,
       round(u.cpu_p50, 1) AS cpu_p50, u.worker_node_type, u.workers,
       coalesce(j.name RLIKE :regex_rede_privada OR j.tags[:tag_rede_privada] IS NOT NULL, false) AS precisa_rede_privada
FROM classic c
JOIN uso u ON u.workspace_id = c.workspace_id AND u.job_id = c.job_id
JOIN execs e ON e.workspace_id = c.workspace_id AND e.job_id = c.job_id
LEFT JOIN j ON j.workspace_id = c.workspace_id AND j.job_id = c.job_id
WHERE e.execucoes >= :execucoes_min
  AND (greatest(0, 1 - u.seg_tarefa / nullif(u.seg_ligado, 0)) >= :fracao_sem_tarefa_min
       OR u.seg_ligado / nullif(e.execucoes, 0) / 60 <= :min_execucao_max
       OR u.cpu_p50 <= :cpu_p50_max)
ORDER BY custo_dbu_usd DESC
