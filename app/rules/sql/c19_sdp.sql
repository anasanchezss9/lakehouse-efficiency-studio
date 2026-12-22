-- C19 (detecção): candidatos a Spark Declarative Pipelines pelos quatro sinais da Q9 do plano:
-- all-purpose, contínuo ou mais de 600 h/30 dias, 3+ tarefas com dependência, falhas. Para o custo
-- único de reprocessar o histórico: tamanho das tabelas que o job escreve (linhagem + métricas de
-- storage), crescimento no período (throughput medido) e custo do job (direto + rateio do all-purpose).
WITH {{ custo }},
cluster_atual AS (
  SELECT workspace_id, cluster_id, cluster_source FROM {{ s.clusters }}
  QUALIFY row_number() OVER (PARTITION BY workspace_id, cluster_id ORDER BY change_time DESC) = 1
),
execucoes AS (
  SELECT workspace_id, run_id, max_by(job_id, period_start_time) AS job_id, max_by(run_type, period_start_time) AS run_type
  FROM {{ s.job_run_timeline }}
  WHERE period_start_time >= date_sub(current_date(), :dias) AND array_contains(split(:workspaces, ','), workspace_id)
  GROUP BY ALL
),
tarefas AS (
  SELECT t.workspace_id, t.job_run_id, t.result_state, cid AS cluster_id,
         timestampdiff(SECOND, t.period_start_time, t.period_end_time) AS seg
  FROM {{ s.job_task_run_timeline }} t LATERAL VIEW OUTER explode(t.compute_ids) c AS cid
  WHERE t.period_start_time >= date_sub(current_date(), :dias) AND array_contains(split(:workspaces, ','), t.workspace_id)
),
por_job AS (
  SELECT tr.workspace_id, e.job_id,
         max(CASE WHEN k.cluster_source IN ('UI', 'API') THEN 1 ELSE 0 END) AS usa_all_purpose,
         sum(tr.seg) / 3600 * 30 / :dias AS horas_30d,
         count_if(tr.result_state IN ('FAILED', 'ERROR', 'TIMED_OUT')) AS falhas
  FROM tarefas tr JOIN execucoes e ON e.workspace_id = tr.workspace_id AND e.run_id = tr.job_run_id
  LEFT JOIN cluster_atual k ON k.workspace_id = tr.workspace_id AND k.cluster_id = tr.cluster_id
  WHERE e.run_type = 'JOB_RUN'
  GROUP BY ALL
)
, deps_job AS (SELECT workspace_id, job_id, count(*) AS tarefas, sum(com_dependencia) AS com_dependencia FROM (
    SELECT workspace_id, job_id, task_key, CASE WHEN size(depends_on_keys) > 0 THEN 1 ELSE 0 END AS com_dependencia
    FROM {{ s.job_tasks }} WHERE delete_time IS NULL
    QUALIFY row_number() OVER (PARTITION BY workspace_id, job_id, task_key ORDER BY change_time DESC) = 1) GROUP BY ALL)
, jobs_atual AS (
  SELECT workspace_id, job_id, name, trigger_type FROM {{ s.jobs }}
  QUALIFY row_number() OVER (PARTITION BY workspace_id, job_id ORDER BY change_time DESC) = 1
)
, alvos AS (
  SELECT DISTINCT workspace_id, entity_metadata.job_info.job_id AS job_id, target_table_full_name AS tabela
  FROM {{ s.table_lineage }}
  WHERE entity_type = 'JOB' AND target_table_full_name IS NOT NULL AND event_date >= date_sub(current_date(), :dias)
    AND array_contains(split(:workspaces, ','), workspace_id)
)
, tamanho AS (
  SELECT catalog_name || '.' || schema_name || '.' || table_name AS tabela, max_by(active_bytes, snapshot_date) AS bytes,
         CASE WHEN max(snapshot_date) > min(snapshot_date)
              THEN max_by(active_bytes, snapshot_date) - min_by(active_bytes, snapshot_date) END AS crescimento
  FROM {{ s.table_metrics_history }}
  WHERE snapshot_date >= date_sub(current_date(), :dias)
  GROUP BY 1
)
, alvo_job AS (
  SELECT a.workspace_id, a.job_id, count(*) AS tabelas_alvo, sum(t.bytes) / 1e9 AS gb_alvo, sum(t.crescimento) / 1e9 AS gb_crescimento
  FROM alvos a JOIN tamanho t ON t.tabela = a.tabela GROUP BY ALL
)
, direto AS (
  SELECT usage_metadata.job_id AS job_id, sum(custo_lista_usd) AS custo_usd FROM custo WHERE usage_metadata.job_id IS NOT NULL GROUP BY 1
)
, ligado AS (
  SELECT workspace_id, cluster_id, sum(timestampdiff(SECOND, start_time, end_time)) / 3600 AS horas
  FROM {{ s.node_timeline }} WHERE driver AND start_time >= date_sub(current_date(), :dias)
    AND array_contains(split(:workspaces, ','), workspace_id) GROUP BY ALL
)
, ap AS (
  SELECT workspace_id, usage_metadata.cluster_id AS cluster_id, sum(custo_lista_usd) AS custo_usd FROM custo
  WHERE sku_name ILIKE '%ALL_PURPOSE%' GROUP BY ALL
)
, horas_job_cluster AS (
  SELECT tr.workspace_id, e.job_id, tr.cluster_id, sum(tr.seg) / 3600 AS horas
  FROM tarefas tr JOIN execucoes e ON e.workspace_id = tr.workspace_id AND e.run_id = tr.job_run_id
  WHERE tr.cluster_id IS NOT NULL GROUP BY ALL
)
-- Rateio do all-purpose pela fração das horas de tarefa no cluster, dividida pelo maior entre as horas ligado e a
-- soma das horas de tarefa de todos os jobs ali: com tarefas sobrepostas, a soma das parcelas não passa do custo.
, rateio AS (
  SELECT h.job_id, sum(a.custo_usd * h.horas / nullif(greatest(l.horas, h.horas_tarefas_cluster), 0)) AS custo_usd
  FROM (SELECT *, sum(horas) OVER (PARTITION BY workspace_id, cluster_id) AS horas_tarefas_cluster FROM horas_job_cluster) h JOIN ap a ON a.workspace_id = h.workspace_id AND a.cluster_id = h.cluster_id
  JOIN ligado l ON l.workspace_id = h.workspace_id AND l.cluster_id = h.cluster_id GROUP BY 1
)
SELECT p.workspace_id, p.job_id, j.name, j.trigger_type, p.usa_all_purpose, round(p.horas_30d, 1) AS horas_30d, p.falhas,
       coalesce(d.tarefas, 1) AS tarefas, coalesce(d.com_dependencia, 0) AS com_dependencia,
       aj.tabelas_alvo, round(aj.gb_alvo, 1) AS gb_alvo, round(aj.gb_crescimento, 2) AS gb_crescimento,
       round(coalesce(dt.custo_usd, 0) + coalesce(r.custo_usd, 0), 2) AS custo_usd
FROM por_job p
LEFT JOIN deps_job d ON d.workspace_id = p.workspace_id AND d.job_id = p.job_id
LEFT JOIN jobs_atual j ON j.workspace_id = p.workspace_id AND j.job_id = p.job_id
LEFT JOIN alvo_job aj ON aj.workspace_id = p.workspace_id AND aj.job_id = p.job_id
LEFT JOIN direto dt ON dt.job_id = p.job_id
LEFT JOIN rateio r ON r.job_id = p.job_id
