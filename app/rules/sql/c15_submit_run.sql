-- C15: execuções disparadas de fora (SUBMIT_RUN), por DAG (run_name normalizado, ver _submit.sql), com o custo:
-- billing direto dos job_ids efêmeros (job compute, serverless) mais o rateio normalizado do all-purpose pelas horas
-- de tarefa. Falha é FAILED, ERROR ou TIMED_OUT, como no C14; o custo das execuções que falharam sai à parte.
WITH {{ custo }}, {{ submit }},
exec AS (
  SELECT r.workspace_id, r.run_id, coalesce(d.dag_id, concat(r.workspace_id, ':', 'sem_nome')) AS dag_id,
         coalesce(d.dag, 'sem_nome') AS dag, max_by(r.result_state, r.period_start_time) AS resultado,
         sum(timestampdiff(SECOND, r.period_start_time, r.period_end_time)) / 3600 AS horas,
         first(r.job_id) AS job_id
  FROM {{ s.job_run_timeline }} r
  LEFT JOIN submit d ON d.workspace_id = r.workspace_id AND d.job_id = r.job_id
  WHERE r.period_start_time >= date_sub(current_date(), :dias) AND r.run_type = 'SUBMIT_RUN'
    AND array_contains(split(:workspaces, ','), r.workspace_id)
  GROUP BY r.workspace_id, r.run_id, d.dag_id, d.dag
),
direto AS (
  SELECT c.workspace_id, c.usage_metadata.job_id AS job_id, sum(c.custo_lista_usd) AS custo_usd
  FROM custo c WHERE c.usage_metadata.job_id IS NOT NULL GROUP BY ALL
),
tarefas AS (
  SELECT t.workspace_id, t.job_run_id AS run_id, cid AS cluster_id,
         sum(timestampdiff(SECOND, t.period_start_time, t.period_end_time)) / 3600 AS horas
  FROM {{ s.job_task_run_timeline }} t LATERAL VIEW explode(t.compute_ids) c AS cid
  WHERE t.period_start_time >= date_sub(current_date(), :dias) AND array_contains(split(:workspaces, ','), t.workspace_id)
  GROUP BY ALL
),
ligado AS (
  SELECT workspace_id, cluster_id, sum(timestampdiff(SECOND, start_time, end_time)) / 3600 AS horas
  FROM {{ s.node_timeline }} WHERE driver AND start_time >= date_sub(current_date(), :dias)
    AND array_contains(split(:workspaces, ','), workspace_id) GROUP BY ALL
),
ap AS (
  SELECT workspace_id, usage_metadata.cluster_id AS cluster_id, sum(custo_lista_usd) AS custo_usd FROM custo
  WHERE sku_name ILIKE '%ALL_PURPOSE%' GROUP BY ALL
),
-- Rateio do all-purpose por execução, normalizado como nos SQL de produtor: a soma das parcelas não passa do custo.
rateio AS (
  SELECT t.workspace_id, t.run_id, sum(a.custo_usd * t.horas / nullif(greatest(l.horas, t.horas_tarefas_cluster), 0)) AS custo_usd
  FROM (SELECT *, sum(horas) OVER (PARTITION BY workspace_id, cluster_id) AS horas_tarefas_cluster FROM tarefas) t
  JOIN ap a ON a.workspace_id = t.workspace_id AND a.cluster_id = t.cluster_id
  JOIN ligado l ON l.workspace_id = t.workspace_id AND l.cluster_id = t.cluster_id
  GROUP BY ALL
),
cl AS (
  SELECT workspace_id, run_id, collect_set(cluster_id) AS clusters FROM tarefas GROUP BY ALL
),
por_exec AS (
  SELECT e.*, coalesce(dr.custo_usd, 0) + coalesce(ra.custo_usd, 0) AS custo_usd, coalesce(ra.custo_usd, 0) AS custo_ap_usd
  FROM exec e
  LEFT JOIN direto dr ON dr.workspace_id = e.workspace_id AND dr.job_id = e.job_id
  LEFT JOIN rateio ra ON ra.workspace_id = e.workspace_id AND ra.run_id = e.run_id
)
SELECT e.workspace_id, e.dag_id, e.dag, count(*) AS execucoes, round(sum(e.horas), 1) AS horas,
       count_if(e.resultado IN ('FAILED', 'ERROR', 'TIMED_OUT')) AS falhas,
       count_if(e.resultado = 'SUCCEEDED') AS sucessos,
       round(sum(e.custo_usd), 2) AS custo_usd, round(sum(e.custo_ap_usd), 2) AS custo_ap_usd,
       round(sum(CASE WHEN e.resultado IN ('FAILED', 'ERROR', 'TIMED_OUT') THEN e.custo_usd ELSE 0 END), 2) AS custo_falhas_usd,
       array_distinct(flatten(collect_list(coalesce(c.clusters, array())))) AS clusters
FROM por_exec e LEFT JOIN cl c ON c.workspace_id = e.workspace_id AND c.run_id = e.run_id
GROUP BY ALL
