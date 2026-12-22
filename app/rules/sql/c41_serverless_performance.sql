-- C41: jobs e pipelines serverless agendados rodando em modo "performance optimized".
-- O modo standard custa menos por execução (partida mais lenta); serve para lote agendado sem SLA de minutos.
-- Fora: jobs sem agendamento (disparo manual ou por API costuma ter SLA de partida) e pipelines contínuos.
WITH {{ custo }},
sl AS (
  SELECT workspace_id,
         CASE WHEN billing_origin_product = 'JOBS' THEN 'job' ELSE 'pipeline' END AS tipo,
         CASE WHEN billing_origin_product = 'JOBS' THEN usage_metadata.job_id ELSE usage_metadata.dlt_pipeline_id END AS objeto_id,
         max(usage_metadata.job_name) AS nome_billing,
         count(DISTINCT coalesce(usage_metadata.job_run_id, usage_metadata.dlt_update_id)) AS execucoes,
         count(DISTINCT usage_date) AS dias,
         sum(custo_lista_usd) AS custo_usd
  FROM custo
  WHERE coalesce(product_features.is_serverless, false)
    AND product_features.performance_target = 'PERFORMANCE_OPTIMIZED'
    AND billing_origin_product IN ('JOBS', 'DLT')
  GROUP BY ALL
),
jb AS (
  SELECT workspace_id, job_id, name, trigger_type, paused, tags, deployment.kind AS deployment_kind, delete_time
  FROM {{ s.jobs }}
  WHERE array_contains(split(:workspaces, ','), workspace_id)
  QUALIFY row_number() OVER (PARTITION BY workspace_id, job_id ORDER BY change_time DESC) = 1
),
rn AS (
  SELECT workspace_id, job_id, count(DISTINCT run_id) AS execucoes
  FROM {{ s.job_run_timeline }}
  WHERE period_start_time >= date_sub(current_date(), :dias) AND array_contains(split(:workspaces, ','), workspace_id)
    AND job_id IN (SELECT objeto_id FROM sl WHERE tipo = 'job' AND custo_usd >= :custo_minimo_usd)
  GROUP BY ALL
),
pl AS (
  SELECT workspace_id, pipeline_id, name, settings.continuous AS continuo, tags, delete_time
  FROM {{ s.pipelines }}
  WHERE array_contains(split(:workspaces, ','), workspace_id)
  QUALIFY row_number() OVER (PARTITION BY workspace_id, pipeline_id ORDER BY change_time DESC) = 1
)
SELECT s.workspace_id, s.tipo, s.objeto_id, coalesce(j.name, p.name, s.nome_billing) AS nome,
       coalesce(j.trigger_type, CASE WHEN p.continuo THEN 'CONTINUOUS' WHEN p.pipeline_id IS NOT NULL THEN 'TRIGGERED' END) AS trigger_type,
       j.deployment_kind, coalesce(j.tags, p.tags) AS tags, coalesce(j.paused, false) AS paused,
       greatest(s.execucoes, coalesce(r.execucoes, 0)) AS execucoes, s.dias, round(s.custo_usd, 2) AS custo_usd
FROM sl s
LEFT JOIN jb j ON s.tipo = 'job' AND j.workspace_id = s.workspace_id AND j.job_id = s.objeto_id
LEFT JOIN rn r ON s.tipo = 'job' AND r.workspace_id = s.workspace_id AND r.job_id = s.objeto_id
LEFT JOIN pl p ON s.tipo = 'pipeline' AND p.workspace_id = s.workspace_id AND p.pipeline_id = s.objeto_id
WHERE s.objeto_id IS NOT NULL
  AND j.delete_time IS NULL AND p.delete_time IS NULL
  AND s.custo_usd >= :custo_minimo_usd
  AND (s.tipo = 'pipeline' OR j.trigger_type IN ('CRON', 'PERIODIC', 'FILE_ARRIVAL', 'TABLE'))
  AND NOT coalesce(p.continuo, false)
ORDER BY custo_usd DESC
