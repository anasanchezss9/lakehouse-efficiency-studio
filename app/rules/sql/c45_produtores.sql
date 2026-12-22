-- C45: produtores (jobs e pipelines que escrevem tabelas na linhagem) com a cadência atual e o custo
-- no período. Cadência do job: intervalo típico entre o início das execuções (job_run_timeline);
-- contínuo quando o gatilho é CONTINUOUS ou o job roda 20 h por dia ou mais. Pipeline: contínuo pelo
-- settings.continuous; a cadência do triggered sai das escritas na linhagem (c45_linhagem.sql).
-- Custo como no C06: direto (job compute, serverless, pipeline) + rateio do all-purpose.
-- DAG: execuções SUBMIT_RUN do orquestrador externo agrupadas pelo run_name (ver _submit.sql); a cadência é o
-- intervalo entre os disparos e o custo soma o de todos os job_ids efêmeros do DAG.
WITH {{ custo }}, {{ submit }},
escritores AS (
  SELECT DISTINCT l.workspace_id,
         coalesce(l.entity_metadata.dlt_pipeline_info.dlt_pipeline_id, d.dag_id, l.entity_metadata.job_info.job_id) AS objeto_id,
         CASE WHEN l.entity_metadata.dlt_pipeline_info.dlt_pipeline_id IS NOT NULL THEN 'pipeline'
              WHEN d.dag_id IS NOT NULL THEN 'dag' ELSE 'job' END AS tipo
  FROM {{ s.table_lineage }} l
  LEFT JOIN submit d ON d.workspace_id = l.workspace_id AND d.job_id = l.entity_metadata.job_info.job_id
  WHERE l.event_date >= date_sub(current_date(), :dias)
    AND array_contains(split(:workspaces, ','), l.workspace_id)
    AND l.target_table_full_name IS NOT NULL
    AND coalesce(l.entity_metadata.dlt_pipeline_info.dlt_pipeline_id, l.entity_metadata.job_info.job_id) IS NOT NULL
),
runs AS (
  SELECT r.workspace_id, coalesce(d.dag_id, r.job_id) AS job_id, r.run_id, min(r.period_start_time) AS ini,
         max(CASE WHEN d.dag_id IS NOT NULL THEN 'EXTERNO' ELSE r.trigger_type END) AS trigger_type,
         sum(timestampdiff(SECOND, r.period_start_time, r.period_end_time)) AS seg
  FROM {{ s.job_run_timeline }} r
  LEFT JOIN submit d ON d.workspace_id = r.workspace_id AND d.job_id = r.job_id
  WHERE r.period_start_time >= date_sub(current_date(), :dias) AND r.run_type IN ('JOB_RUN', 'SUBMIT_RUN')
    AND array_contains(split(:workspaces, ','), r.workspace_id)
    AND coalesce(d.dag_id, r.job_id) IN (SELECT objeto_id FROM escritores WHERE tipo IN ('job', 'dag'))
  GROUP BY ALL
),
exec AS (
  SELECT workspace_id, job_id, count(*) AS execucoes, count(DISTINCT date(ini)) AS dias_exec,
         percentile_approx(gap, 0.5) AS intervalo_p50_min, max_by(trigger_type, ini) AS trigger_type,
         sum(seg) / 3600 AS horas, avg(seg) / 60 AS duracao_media_min, max(ini) AS ultima_execucao
  FROM (SELECT *, timestampdiff(MINUTE, lag(ini) OVER (PARTITION BY workspace_id, job_id ORDER BY ini), ini) AS gap FROM runs)
  GROUP BY ALL
),
direto AS (
  SELECT coalesce(c.usage_metadata.dlt_pipeline_id, d.dag_id, c.usage_metadata.job_id) AS objeto_id, sum(c.custo_lista_usd) AS custo_usd,
         sum(c.usage_quantity) AS dbu
  FROM custo c LEFT JOIN submit d ON d.workspace_id = c.workspace_id AND d.job_id = c.usage_metadata.job_id
  WHERE coalesce(c.usage_metadata.dlt_pipeline_id, c.usage_metadata.job_id) IS NOT NULL GROUP BY 1
),
tarefas AS (
  SELECT t.workspace_id, coalesce(d.dag_id, t.job_id) AS job_id, cid AS cluster_id,
         sum(timestampdiff(SECOND, t.period_start_time, t.period_end_time)) / 3600 AS horas
  FROM {{ s.job_task_run_timeline }} t
  LEFT JOIN submit d ON d.workspace_id = t.workspace_id AND d.job_id = t.job_id
  LATERAL VIEW explode(t.compute_ids) c AS cid
  WHERE t.period_start_time >= date_sub(current_date(), :dias) AND array_contains(split(:workspaces, ','), t.workspace_id)
    AND coalesce(d.dag_id, t.job_id) IN (SELECT objeto_id FROM escritores WHERE tipo IN ('job', 'dag'))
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
jobs AS (
  SELECT workspace_id, job_id, name, tags, trigger_type, paused, deployment.kind AS deployment_kind
  FROM {{ s.jobs }} WHERE array_contains(split(:workspaces, ','), workspace_id)
  QUALIFY row_number() OVER (PARTITION BY workspace_id, job_id ORDER BY change_time DESC) = 1
),
pipes AS (
  SELECT workspace_id, pipeline_id, name, settings.continuous AS continuo, settings.serverless AS serverless
  FROM {{ s.pipelines }} WHERE array_contains(split(:workspaces, ','), workspace_id)
  QUALIFY row_number() OVER (PARTITION BY workspace_id, pipeline_id ORDER BY change_time DESC) = 1
)
SELECT e.tipo, e.objeto_id, e.workspace_id,
       coalesce(j.name, p.name, CASE WHEN e.tipo = 'dag' THEN substr(e.objeto_id, length(e.workspace_id) + 2) END) AS nome,
       coalesce(x.trigger_type, j.trigger_type)                               AS trigger_type,
       j.paused, j.deployment_kind, j.tags,
       CASE WHEN e.tipo = 'pipeline' THEN coalesce(p.continuo, false)
            ELSE coalesce(x.trigger_type, j.trigger_type) = 'CONTINUOUS'
                 OR coalesce(x.horas, 0) / greatest(coalesce(x.dias_exec, 1), 1) >= 20 END AS continuo,
       p.serverless                                                           AS pipeline_serverless,
       x.execucoes, x.dias_exec, x.intervalo_p50_min, round(x.horas, 2) AS horas,
       round(x.duracao_media_min, 1) AS duracao_media_min, x.ultima_execucao,
       round(coalesce(d.custo_usd, 0), 2)                                     AS custo_direto_usd,
       round(coalesce(r.custo_usd, 0), 2)                                     AS custo_ap_usd
FROM escritores e
LEFT JOIN exec x   ON e.tipo IN ('job', 'dag') AND x.workspace_id = e.workspace_id AND x.job_id = e.objeto_id
LEFT JOIN jobs j   ON e.tipo = 'job' AND j.workspace_id = e.workspace_id AND j.job_id = e.objeto_id
LEFT JOIN pipes p  ON e.tipo = 'pipeline' AND p.workspace_id = e.workspace_id AND p.pipeline_id = e.objeto_id
LEFT JOIN direto d ON d.objeto_id = e.objeto_id
LEFT JOIN rateio r ON e.tipo IN ('job', 'dag') AND r.job_id = e.objeto_id
