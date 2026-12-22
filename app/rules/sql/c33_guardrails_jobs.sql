-- C33: guard-rails de jobs (autoatendimento). Jobs sem timeout nem regra de saúde de duração,
-- com execução muito longa (absoluta ou contra a própria mediana) ou com job cluster grande.
-- Custo direto pelo billing (job compute e serverless); all-purpose fica no C02. O custo em risco é
-- a parte das horas acima de fator × mediana.
WITH {{ custo }},
j AS (
  SELECT workspace_id, job_id, name, creator_user_name, run_as_user_name, tags, deployment.kind AS deployment_kind,
         coalesce(timeout_seconds, 0) AS timeout_seconds,
         exists(coalesce(health_rules, array()), r -> r.metric = 'RUN_DURATION_SECONDS') AS tem_regra_duracao,
         paused, trigger_type
  FROM {{ s.jobs }}
  WHERE array_contains(split(:workspaces, ','), workspace_id)
  QUALIFY row_number() OVER (PARTITION BY workspace_id, job_id ORDER BY change_time DESC) = 1
      AND delete_time IS NULL
),
tarefas AS (
  SELECT workspace_id, job_id, task_key, timeout_seconds
  FROM {{ s.job_tasks }}
  WHERE array_contains(split(:workspaces, ','), workspace_id)
  QUALIFY row_number() OVER (PARTITION BY workspace_id, job_id, task_key ORDER BY change_time DESC) = 1
      AND delete_time IS NULL
),
tst AS (
  SELECT workspace_id, job_id, count(*) AS tarefas, count_if(coalesce(timeout_seconds, 0) = 0) AS tarefas_sem_timeout
  FROM tarefas GROUP BY ALL
),
runs AS (
  SELECT workspace_id, job_id, run_id,
         sum(timestampdiff(SECOND, period_start_time, period_end_time)) / 3600 AS horas
  FROM {{ s.job_run_timeline }}
  WHERE period_start_time >= date_sub(current_date(), :dias) AND run_type = 'JOB_RUN'
    AND array_contains(split(:workspaces, ','), workspace_id)
  GROUP BY ALL
),
dur AS (
  SELECT workspace_id, job_id, count(*) AS execucoes,
         percentile(horas, 0.5) AS horas_p50, max(horas) AS horas_max,
         count_if(horas >= :horas_max_alerta) AS execucoes_longas
  FROM runs GROUP BY ALL
),
excesso AS (
  SELECT r.workspace_id, r.job_id, sum(r.horas) AS horas_total,
         sum(greatest(0, r.horas - :fator_mediana * d.horas_p50)) AS horas_excesso
  FROM runs r JOIN dur d ON d.workspace_id = r.workspace_id AND d.job_id = r.job_id
  GROUP BY ALL
),
tamanho AS (       -- maior job cluster usado pelo job no período
  SELECT t.workspace_id, t.job_id,
         max(coalesce(c.max_autoscale_workers, c.worker_count)) AS workers_max,
         max_by(c.worker_node_type, coalesce(c.max_autoscale_workers, c.worker_count)) AS tipo_no
  FROM (SELECT workspace_id, job_id, explode(compute_ids) AS cid
        FROM {{ s.job_task_run_timeline }}
        WHERE period_start_time >= date_sub(current_date(), :dias)
          AND array_contains(split(:workspaces, ','), workspace_id)) t
  JOIN {{ s.clusters }} c ON c.workspace_id = t.workspace_id AND c.cluster_id = t.cid AND c.cluster_source = 'JOB'
  GROUP BY ALL
),
custo_job AS (
  SELECT workspace_id, usage_metadata.job_id AS job_id, sum(custo_lista_usd) AS custo_usd,
         max_by(usage_metadata.job_run_id, custo_lista_usd) AS run_mais_cara
  FROM custo WHERE usage_metadata.job_id IS NOT NULL GROUP BY ALL
)
SELECT j.workspace_id, j.job_id, j.name, j.creator_user_name, j.run_as_user_name, j.deployment_kind, j.trigger_type,
       j.tags, j.tags[:tag_chave] AS area,
       j.timeout_seconds, j.tem_regra_duracao, t.tarefas, t.tarefas_sem_timeout,
       d.execucoes, round(d.horas_p50, 2) AS horas_p50, round(d.horas_max, 2) AS horas_max, d.execucoes_longas,
       round(x.horas_total, 1) AS horas_total, round(x.horas_excesso, 1) AS horas_excesso,
       tm.workers_max, tm.tipo_no,
       round(c.custo_usd, 2) AS custo_usd, c.run_mais_cara,
       (j.timeout_seconds = 0 AND NOT j.tem_regra_duracao)                       AS sem_guard_rail,
       d.horas_max >= :horas_max_alerta OR d.horas_max >= :fator_mediana * d.horas_p50 AS execucao_anomala,
       coalesce(tm.workers_max, 0) >= :workers_alerta                            AS cluster_grande
FROM j
JOIN dur d ON d.workspace_id = j.workspace_id AND d.job_id = j.job_id
LEFT JOIN excesso x ON x.workspace_id = j.workspace_id AND x.job_id = j.job_id
LEFT JOIN tst t ON t.workspace_id = j.workspace_id AND t.job_id = j.job_id
LEFT JOIN tamanho tm ON tm.workspace_id = j.workspace_id AND tm.job_id = j.job_id
LEFT JOIN custo_job c ON c.workspace_id = j.workspace_id AND c.job_id = j.job_id
WHERE (j.timeout_seconds = 0 AND NOT j.tem_regra_duracao)
  AND ((coalesce(j.trigger_type, '') <> 'CONTINUOUS'
        AND (d.horas_max >= :horas_max_alerta
             OR (d.execucoes >= :execucoes_min AND d.horas_max >= :fator_mediana * d.horas_p50 AND d.horas_max >= 1)))
       OR coalesce(tm.workers_max, 0) >= :workers_alerta)
ORDER BY custo_usd DESC NULLS LAST
