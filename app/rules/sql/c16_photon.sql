-- C16 (Photon): jobs e DAGs do orquestrador externo (SUBMIT_RUN agrupado, ver _submit.sql) em job compute classic sem
-- Photon, com execuções longas. A flag vem do billing (product_features.is_photon). A duração é a de cada execução
-- (soma das fatias horárias da timeline, não só a última). A VM entra pelas horas de nó dos clusters usados (com o
-- tipo de nó dos workers), para o ponto de equilíbrio considerar o tempo de VM que o Photon economiza. Jobs contínuos
-- ou com execução de 12 h ou mais (streaming, inclusive com estado, que o Photon não cobre) ficam de fora.
WITH {{ custo }}, {{ submit }},
uso AS (
  SELECT c.workspace_id, coalesce(d.dag_id, c.usage_metadata.job_id) AS produtor_id,
         max(CASE WHEN d.dag_id IS NOT NULL THEN 'dag' ELSE 'job' END) AS tipo,
         sum(c.usage_quantity) AS dbus, sum(c.custo_lista_usd) AS custo_usd,
         max(CASE WHEN c.product_features.is_photon THEN 1 ELSE 0 END) AS usa_photon,
         max(CASE WHEN c.product_features.is_serverless THEN 1 ELSE 0 END) AS serverless
  FROM custo c
  LEFT JOIN submit d ON d.workspace_id = c.workspace_id AND d.job_id = c.usage_metadata.job_id
  WHERE c.usage_metadata.job_id IS NOT NULL AND c.sku_name ILIKE '%JOBS%'
  GROUP BY ALL
),
por_execucao AS (
  SELECT r.workspace_id, coalesce(d.dag_id, r.job_id) AS produtor_id, r.run_id,
         sum(timestampdiff(SECOND, r.period_start_time, r.period_end_time)) AS seg,
         max_by(r.result_state, r.period_end_time) AS resultado
  FROM {{ s.job_run_timeline }} r
  LEFT JOIN submit d ON d.workspace_id = r.workspace_id AND d.job_id = r.job_id
  WHERE r.period_start_time >= date_sub(current_date(), :dias)
    AND r.run_type IN ('JOB_RUN', 'SUBMIT_RUN')
    AND array_contains(split(:workspaces, ','), r.workspace_id)
  GROUP BY ALL
),
execucoes AS (
  SELECT workspace_id, produtor_id, count(*) AS execucoes, avg(seg) / 60 AS duracao_media_min,
         max(seg) / 3600 AS execucao_max_h, sum(seg) / 3600 AS horas
  FROM por_execucao WHERE resultado = 'SUCCEEDED'
  GROUP BY ALL
),
clusters_produtor AS (
  SELECT DISTINCT t.workspace_id, coalesce(d.dag_id, t.job_id) AS produtor_id, cid AS cluster_id
  FROM {{ s.job_task_run_timeline }} t
  LEFT JOIN submit d ON d.workspace_id = t.workspace_id AND d.job_id = t.job_id
  LATERAL VIEW explode(t.compute_ids) c AS cid
  WHERE t.period_start_time >= date_sub(current_date(), :dias) AND array_contains(split(:workspaces, ','), t.workspace_id)
),
cl AS (
  SELECT workspace_id, cluster_id, worker_node_type, cluster_source
  FROM {{ s.clusters }}
  WHERE array_contains(split(:workspaces, ','), workspace_id)
  QUALIFY row_number() OVER (PARTITION BY workspace_id, cluster_id ORDER BY change_time DESC) = 1
),
nos AS (
  SELECT workspace_id, cluster_id, sum(timestampdiff(SECOND, start_time, end_time)) / 3600 AS horas_no
  FROM {{ s.node_timeline }}
  WHERE start_time >= date_sub(current_date(), :dias) AND array_contains(split(:workspaces, ','), workspace_id)
  GROUP BY ALL
),
vm AS (
  SELECT p.workspace_id, p.produtor_id, max(c.worker_node_type) AS worker_node_type, sum(n.horas_no) AS horas_no
  FROM clusters_produtor p
  JOIN cl c ON c.workspace_id = p.workspace_id AND c.cluster_id = p.cluster_id AND c.cluster_source = 'JOB'
  LEFT JOIN nos n ON n.workspace_id = p.workspace_id AND n.cluster_id = p.cluster_id
  GROUP BY ALL
),
jobs_atual AS (
  SELECT workspace_id, job_id, name, tags, deployment.kind AS deployment_kind, trigger_type
  FROM {{ s.jobs }}
  WHERE array_contains(split(:workspaces, ','), workspace_id)
  QUALIFY row_number() OVER (PARTITION BY workspace_id, job_id ORDER BY change_time DESC) = 1
)
SELECT u.workspace_id, u.produtor_id AS job_id, u.tipo,
       coalesce(j.name, CASE WHEN u.tipo = 'dag' THEN substr(u.produtor_id, length(u.workspace_id) + 2) END) AS name,
       j.tags, j.deployment_kind, round(u.dbus, 2) AS dbus,
       round(u.custo_usd, 2) AS custo_usd, e.execucoes, round(e.duracao_media_min, 1) AS duracao_media_min,
       round(e.horas, 2) AS horas, v.worker_node_type, round(v.horas_no, 2) AS horas_no
FROM uso u
JOIN execucoes e ON e.workspace_id = u.workspace_id AND e.produtor_id = u.produtor_id
LEFT JOIN jobs_atual j ON u.tipo = 'job' AND j.workspace_id = u.workspace_id AND j.job_id = u.produtor_id
LEFT JOIN vm v ON v.workspace_id = u.workspace_id AND v.produtor_id = u.produtor_id
WHERE u.usa_photon = 0 AND u.serverless = 0
  AND e.execucao_max_h < 12
  AND coalesce(j.trigger_type, '') <> 'CONTINUOUS'
