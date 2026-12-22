-- C06: custo do near real time. Jobs com 48 execuções por dia ou mais (ou contínuos) e jobs caros de
-- média frequência (12 por dia ou mais acima de um custo mínimo, como "a cada 50 minutos"), com o custo
-- direto (job compute, serverless) e o rateio do all-purpose pelas horas de tarefa.
WITH {{ custo }},
exec AS (
  SELECT workspace_id, job_id, count(DISTINCT run_id) / greatest(count(DISTINCT date(period_start_time)), 1) AS execucoes_dia,
         max(trigger_type) AS trigger_type,
         sum(timestampdiff(SECOND, period_start_time, period_end_time)) / 3600 / greatest(count(DISTINCT date(period_start_time)), 1) AS horas_dia
  FROM {{ s.job_run_timeline }}
  WHERE period_start_time >= date_sub(current_date(), :dias) AND run_type = 'JOB_RUN'
    AND array_contains(split(:workspaces, ','), workspace_id)
  GROUP BY ALL
),
direto AS (
  SELECT usage_metadata.job_id AS job_id, sum(custo_lista_usd) AS custo_usd FROM custo
  WHERE usage_metadata.job_id IS NOT NULL GROUP BY 1
),
tarefas AS (
  SELECT t.workspace_id, t.job_id, cid AS cluster_id, sum(timestampdiff(SECOND, t.period_start_time, t.period_end_time)) / 3600 AS horas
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
-- Rateio do all-purpose pela fração das horas de tarefa no cluster, dividida pelo maior entre as horas ligado e a
-- soma das horas de tarefa de todos os jobs ali: com tarefas sobrepostas, a soma das parcelas não passa do custo.
rateio AS (
  SELECT t.job_id, sum(a.custo_usd * t.horas / nullif(greatest(l.horas, t.horas_tarefas_cluster), 0)) AS custo_usd
  FROM (SELECT *, sum(horas) OVER (PARTITION BY workspace_id, cluster_id) AS horas_tarefas_cluster FROM tarefas) t JOIN ap a ON a.workspace_id = t.workspace_id AND a.cluster_id = t.cluster_id
  JOIN ligado l ON l.workspace_id = t.workspace_id AND l.cluster_id = t.cluster_id GROUP BY 1
),
nomes AS (
  SELECT workspace_id, job_id, name, deployment.kind AS deployment_kind FROM {{ s.jobs }}
  WHERE array_contains(split(:workspaces, ','), workspace_id)
  QUALIFY row_number() OVER (PARTITION BY workspace_id, job_id ORDER BY change_time DESC) = 1
)
SELECT e.workspace_id, e.job_id, n.name, n.deployment_kind, e.trigger_type, round(e.execucoes_dia, 1) AS execucoes_dia,
       round(e.horas_dia, 1) AS horas_dia, round(coalesce(d.custo_usd, 0), 2) AS custo_direto_usd,
       round(coalesce(r.custo_usd, 0), 2) AS custo_ap_usd
FROM exec e
LEFT JOIN direto d ON d.job_id = e.job_id
LEFT JOIN rateio r ON r.job_id = e.job_id
LEFT JOIN nomes n ON n.workspace_id = e.workspace_id AND n.job_id = e.job_id
WHERE e.execucoes_dia >= :execucoes_min OR e.trigger_type = 'CONTINUOUS' OR e.horas_dia >= 20
   OR (e.execucoes_dia >= :execucoes_min_caro
       AND coalesce(d.custo_usd, 0) + coalesce(r.custo_usd, 0) >= :custo_minimo_usd)
