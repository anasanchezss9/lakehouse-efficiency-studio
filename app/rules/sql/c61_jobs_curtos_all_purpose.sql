-- C61: jobs curtos e frequentes em all-purpose compartilhado (JOB_RUN e SUBMIT_RUN), um por job.
-- O Python compara os caminhos (pool, serverless, job compute sem pool, all-purpose dimensionado).
-- Partida medida: nos job clusters do workspace, 1º nó no node_timeline − início da 1ª tarefa
-- (o início do run e o da 1ª tarefa coincidem nas system tables: a partida fica dentro da tarefa).
-- Rede interna: nome/tag da instalação e, pela linhagem, leitura de path fora do Unity Catalog.
WITH {{ custo }},
ap AS (
  SELECT workspace_id, cluster_id, cluster_name, owned_by, policy_id, tags, worker_node_type,
         coalesce(max_autoscale_workers, worker_count) AS workers, auto_termination_minutes
  FROM {{ s.clusters }}
  WHERE cluster_source IN ('UI', 'API')
    AND array_contains(split(:workspaces, ','), workspace_id)
  QUALIFY row_number() OVER (PARTITION BY workspace_id, cluster_id ORDER BY change_time DESC) = 1
),
execucoes AS (
  SELECT workspace_id, run_id,
         max_by(run_type, period_start_time) AS run_type,
         max_by(run_name, period_start_time) AS run_name,
         max_by(job_id,   period_start_time) AS job_id
  FROM {{ s.job_run_timeline }}
  WHERE period_start_time >= date_sub(current_date(), :dias)
    AND array_contains(split(:workspaces, ','), workspace_id)
    AND run_type IN ('JOB_RUN', 'SUBMIT_RUN')
  GROUP BY ALL
),
tarefas AS (
  SELECT t.workspace_id, t.job_run_id, cid AS cluster_id, date(t.period_start_time) AS dia,
         timestampdiff(SECOND, t.period_start_time, t.period_end_time) AS seg
  FROM {{ s.job_task_run_timeline }} t
  LATERAL VIEW explode(t.compute_ids) c AS cid
  WHERE t.period_start_time >= date_sub(current_date(), :dias)
    AND array_contains(split(:workspaces, ','), t.workspace_id)
),
por_job AS (
  SELECT t.workspace_id, t.cluster_id, e.run_type,
         CASE WHEN e.run_type = 'JOB_RUN' THEN e.job_id
              ELSE regexp_replace(coalesce(e.run_name, 'sem_nome'), :regex_run_name, '') END AS job_chave,
         max(CASE WHEN e.run_type = 'JOB_RUN' THEN e.job_id END)                      AS job_id,
         max_by(CASE WHEN e.run_type = 'JOB_RUN' THEN e.run_name
                     ELSE regexp_replace(coalesce(e.run_name, 'sem_nome'), :regex_run_name, '') END, t.dia) AS nome,
         count(DISTINCT t.job_run_id)                                                 AS execucoes,
         count(DISTINCT t.dia)                                                        AS dias_com_execucao,
         percentile(t.seg, 0.5) / 60                                                  AS duracao_p50_min,
         sum(t.seg) / 3600                                                            AS horas_tarefa
  FROM tarefas t
  JOIN ap ON ap.workspace_id = t.workspace_id AND ap.cluster_id = t.cluster_id
  JOIN execucoes e ON e.workspace_id = t.workspace_id AND e.run_id = t.job_run_id
  GROUP BY 1, 2, 3, 4
),
tarefa_cluster AS (
  SELECT workspace_id, cluster_id, sum(horas_tarefa) AS horas_tarefa_cluster FROM por_job GROUP BY ALL
),
j AS (
  SELECT workspace_id, job_id, name, tags
  FROM {{ s.jobs }}
  WHERE array_contains(split(:workspaces, ','), workspace_id)
  QUALIFY row_number() OVER (PARTITION BY workspace_id, job_id ORDER BY change_time DESC) = 1
),
leituras AS (
  SELECT workspace_id, entity_metadata.job_info.job_id AS job_id,
         count(CASE WHEN source_table_full_name IS NOT NULL THEN 1 END)                         AS leituras_uc,
         count(CASE WHEN source_table_full_name IS NULL AND source_path IS NOT NULL THEN 1 END)  AS leituras_path
  FROM {{ s.table_lineage }}
  WHERE event_date >= date_sub(current_date(), :dias)
    AND array_contains(split(:workspaces, ','), workspace_id)
    AND entity_metadata.job_info.job_id IS NOT NULL
    AND (source_table_full_name IS NOT NULL OR source_path IS NOT NULL)
  GROUP BY ALL
),
horas_ligado AS (
  SELECT workspace_id, cluster_id,
         sum(timestampdiff(SECOND, start_time, end_time)) / 3600 AS horas_ligado,
         count(DISTINCT date(start_time))                       AS dias_observados
  FROM {{ s.node_timeline }}
  WHERE driver
    AND start_time >= date_sub(current_date(), :dias)
    AND array_contains(split(:workspaces, ','), workspace_id)
  GROUP BY ALL
),
custo_cluster AS (
  SELECT workspace_id, usage_metadata.cluster_id AS cluster_id, sum(custo_lista_usd) AS custo_usd
  FROM custo
  WHERE sku_name ILIKE '%ALL_PURPOSE%'
  GROUP BY ALL
),
jc AS (
  SELECT workspace_id, cluster_id
  FROM {{ s.clusters }}
  WHERE cluster_source = 'JOB' AND create_time >= date_sub(current_date(), :dias)
    AND array_contains(split(:workspaces, ','), workspace_id)
  GROUP BY ALL
),
jc_task AS (
  SELECT t.workspace_id, cid AS cluster_id, min(t.period_start_time) AS ini_tarefa
  FROM {{ s.job_task_run_timeline }} t
  LATERAL VIEW explode(t.compute_ids) c AS cid
  WHERE t.period_start_time >= date_sub(current_date(), :dias)
    AND array_contains(split(:workspaces, ','), t.workspace_id)
  GROUP BY ALL
),
jc_no AS (
  SELECT workspace_id, cluster_id, min(start_time) AS ini_no
  FROM {{ s.node_timeline }}
  WHERE driver AND start_time >= date_sub(current_date(), :dias)
    AND array_contains(split(:workspaces, ','), workspace_id)
  GROUP BY ALL
),
partida AS (
  SELECT jc.workspace_id,
         count(*)                                                                AS partida_amostras,
         percentile(timestampdiff(SECOND, jt.ini_tarefa, n.ini_no), 0.5) / 60    AS partida_p50_min,
         percentile(timestampdiff(SECOND, jt.ini_tarefa, n.ini_no), 0.9) / 60    AS partida_p90_min
  FROM jc
  JOIN jc_task jt ON jt.workspace_id = jc.workspace_id AND jt.cluster_id = jc.cluster_id
  JOIN jc_no n    ON n.workspace_id = jc.workspace_id  AND n.cluster_id = jc.cluster_id
  GROUP BY ALL
)
SELECT p.workspace_id, p.cluster_id, ap.cluster_name, ap.owned_by, ap.policy_id, ap.tags[:tag_chave] AS area,
       ap.worker_node_type, ap.workers, ap.auto_termination_minutes,
       p.run_type, p.job_chave, p.job_id, coalesce(j.name, p.nome) AS nome, j.tags AS job_tags,
       p.execucoes, p.dias_com_execucao, round(p.duracao_p50_min, 2) AS duracao_p50_min,
       round(p.horas_tarefa, 2) AS horas_tarefa, round(tc.horas_tarefa_cluster, 2) AS horas_tarefa_cluster,
       round(h.horas_ligado, 1) AS horas_ligado, h.dias_observados, round(cc.custo_usd, 2) AS custo_cluster_usd,
       coalesce(l.leituras_uc, 0) AS leituras_uc, coalesce(l.leituras_path, 0) AS leituras_path,
       coalesce(coalesce(j.name, p.nome) RLIKE :regex_rede_privada OR ap.cluster_name RLIKE :regex_rede_privada
                OR j.tags[:tag_rede_privada] IS NOT NULL OR ap.tags[:tag_rede_privada] IS NOT NULL, false) AS rede_configuracao,
       coalesce(pt.partida_amostras, 0) AS partida_amostras, round(pt.partida_p50_min, 2) AS partida_p50_min,
       round(pt.partida_p90_min, 2) AS partida_p90_min
FROM por_job p
JOIN ap ON ap.workspace_id = p.workspace_id AND ap.cluster_id = p.cluster_id
LEFT JOIN tarefa_cluster tc ON tc.workspace_id = p.workspace_id AND tc.cluster_id = p.cluster_id
LEFT JOIN j ON j.workspace_id = p.workspace_id AND j.job_id = p.job_id
LEFT JOIN leituras l ON l.workspace_id = p.workspace_id AND l.job_id = p.job_id
LEFT JOIN horas_ligado h ON h.workspace_id = p.workspace_id AND h.cluster_id = p.cluster_id
LEFT JOIN custo_cluster cc ON cc.workspace_id = p.workspace_id AND cc.cluster_id = p.cluster_id
LEFT JOIN partida pt ON pt.workspace_id = p.workspace_id
WHERE p.execucoes >= :execucoes_min
  AND p.execucoes / greatest(p.dias_com_execucao, 1) >= :execucoes_dia_min
ORDER BY custo_cluster_usd DESC NULLS LAST, p.execucoes DESC
