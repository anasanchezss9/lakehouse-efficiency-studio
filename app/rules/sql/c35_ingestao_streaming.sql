-- C35: custo atual da ingestão por streaming (tabelas da camada de entrada escritas com alta
-- frequência), com GB/dia pela evolução do tamanho (managed) e a simulação do Zerobus Ingest
-- (DBU por GB x preço de lista do Jobs Serverless). É a base do "Kafka/Debezium vs Zerobus vs
-- Lakeflow Connect": custos fora do Databricks (Kafka, Debezium, gateway) entram como parâmetro.
-- O custo do produtor soma o billing direto (job compute, pipeline) e o rateio do all-purpose pelas
-- horas de tarefa (em all-purpose o billing não traz job_id).
WITH {{ custo }},
escritas AS (
  SELECT workspace_id, target_table_full_name AS tabela,
         max_by(entity_type, event_time) AS produtor_tipo,
         max_by(coalesce(entity_metadata.job_info.job_id, entity_metadata.dlt_pipeline_info.dlt_pipeline_id,
                         entity_metadata.notebook_id, entity_id), event_time) AS produtor_id,
         count(DISTINCT event_id) / greatest(count(DISTINCT event_date), 1) AS escritas_dia,
         max_by(source_type, event_time) AS tipo_fonte
  FROM {{ s.table_lineage }}
  WHERE event_date >= date_sub(current_date(), :dias) AND target_table_full_name IS NOT NULL
    AND array_contains(split(:workspaces, ','), workspace_id)
    AND target_table_full_name RLIKE :regex_camada_ingestao
  GROUP BY ALL
),
tamanho AS (
  SELECT catalog_name || '.' || schema_name || '.' || table_name AS tabela,
         CASE WHEN max(snapshot_date) > min(snapshot_date)       -- uma foto só: crescimento desconhecido
              THEN (max_by(active_bytes, snapshot_date) - min_by(active_bytes, snapshot_date))
                   / datediff(max(snapshot_date), min(snapshot_date)) / 1e9 END AS gb_dia,
         max_by(active_bytes, snapshot_date) / 1e9 AS gb_atual
  FROM {{ s.table_metrics_history }}
  WHERE snapshot_date >= date_sub(current_date(), :dias)
  GROUP BY 1
),
direto AS (
  SELECT coalesce(usage_metadata.job_id, usage_metadata.dlt_pipeline_id) AS produtor_id, sum(custo_lista_usd) AS custo_usd
  FROM custo WHERE coalesce(usage_metadata.job_id, usage_metadata.dlt_pipeline_id) IS NOT NULL GROUP BY 1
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
  SELECT t.job_id AS produtor_id, sum(a.custo_usd * t.horas / nullif(greatest(l.horas, t.horas_tarefas_cluster), 0)) AS custo_usd
  FROM (SELECT *, sum(horas) OVER (PARTITION BY workspace_id, cluster_id) AS horas_tarefas_cluster FROM tarefas) t JOIN ap a ON a.workspace_id = t.workspace_id AND a.cluster_id = t.cluster_id
  JOIN ligado l ON l.workspace_id = t.workspace_id AND l.cluster_id = t.cluster_id GROUP BY 1
),
custo_produtor AS (
  SELECT produtor_id, sum(custo_usd) AS custo_usd FROM (SELECT * FROM direto UNION ALL SELECT * FROM rateio) GROUP BY 1
),
tabelas_por_produtor AS (SELECT produtor_id, count(*) AS tabelas FROM escritas GROUP BY 1),
nuvem AS (
  SELECT workspace_id, max(cloud) AS cloud FROM {{ s.billing_usage }}
  WHERE usage_date >= date_sub(current_date(), 3) AND array_contains(split(:workspaces, ','), workspace_id)
  GROUP BY 1
),
preco_serverless AS (   -- menor preço de lista de Jobs Serverless da cloud (região exata no adaptador)
  SELECT cloud, min(pricing.effective_list.default) AS usd_dbu
  FROM {{ s.list_prices }}
  WHERE price_end_time IS NULL AND currency_code = 'USD' AND sku_name RLIKE '^(PREMIUM|ENTERPRISE)_JOBS_SERVERLESS_COMPUTE'
  GROUP BY 1
)
SELECT e.workspace_id, e.tabela, e.produtor_tipo, e.produtor_id, e.tipo_fonte, round(e.escritas_dia, 1) AS escritas_dia,
       round(t.gb_dia, 3) AS gb_dia, round(t.gb_atual, 1) AS gb_atual, tp.tabelas AS tabelas_do_produtor,
       round(c.custo_usd / tp.tabelas, 2) AS custo_produtor_rateado_usd,
       round(ps.usd_dbu, 3) AS usd_dbu_serverless,
       round(greatest(t.gb_dia, 0) * :dias * :dbu_por_gb * ps.usd_dbu, 2) AS zerobus_simulado_usd
FROM escritas e
LEFT JOIN tamanho t ON t.tabela = e.tabela
LEFT JOIN custo_produtor c ON c.produtor_id = e.produtor_id
LEFT JOIN tabelas_por_produtor tp ON tp.produtor_id = e.produtor_id
LEFT JOIN nuvem n ON n.workspace_id = e.workspace_id
LEFT JOIN preco_serverless ps ON ps.cloud = n.cloud
WHERE e.escritas_dia >= :escritas_dia_min
ORDER BY custo_produtor_rateado_usd DESC NULLS LAST
