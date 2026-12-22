-- C43: clusters classic com workers on-demand onde spot/preemptible serve (o driver fica on-demand).
-- A economia é de VM da nuvem, não de DBU: entra pelo adaptador (preço de VM) ou por cloud_infra_cost.
-- Pipelines ficam com o C19; clusters que rodam jobs contínuos saem no Python (preempção custa mais), e os com
-- sinal de streaming (tarefas longas ou sobrepostas, _streaming.sql) saem aqui.
WITH {{ custo }}, {{ streaming }},
cl AS (
  SELECT workspace_id, cluster_id, cluster_name, cluster_source, owned_by, worker_node_type, driver_node_type, tags,
         coalesce(aws_attributes.availability, azure_attributes.availability, gcp_attributes.availability,
                  CASE WHEN gcp_attributes.use_preemptible_executors THEN 'PREEMPTIBLE_GCP'
                       WHEN gcp_attributes IS NOT NULL THEN 'ON_DEMAND_GCP' END) AS availability,
         coalesce(aws_attributes.first_on_demand, azure_attributes.first_on_demand) AS first_on_demand,
         coalesce(max_autoscale_workers, worker_count, 0) AS workers_max,
         coalesce(min_autoscale_workers, worker_count, 0) AS workers_min
  FROM {{ s.clusters }}
  WHERE array_contains(split(:workspaces, ','), workspace_id)
  QUALIFY row_number() OVER (PARTITION BY workspace_id, cluster_id ORDER BY change_time DESC) = 1
),
cc AS (
  SELECT workspace_id, usage_metadata.cluster_id AS cluster_id, max(usage_metadata.job_id) AS job_id,
         sum(custo_lista_usd) AS custo_dbu_usd, count(DISTINCT usage_date) AS dias
  FROM custo WHERE usage_metadata.cluster_id IS NOT NULL GROUP BY ALL
),
tr AS (          -- cluster -> job pelas tarefas do período (job clusters cujo billing vem só por job)
  SELECT workspace_id, job_id, explode(compute_ids) AS cluster_id
  FROM {{ s.job_task_run_timeline }}
  WHERE period_start_time >= date_sub(current_date(), :dias) AND array_contains(split(:workspaces, ','), workspace_id)
),
jc AS (SELECT DISTINCT workspace_id, job_id, cluster_id FROM tr),
cj AS (
  SELECT workspace_id, usage_metadata.job_id AS job_id, sum(custo_lista_usd) AS custo_dbu_usd, count(DISTINCT usage_date) AS dias
  FROM custo
  WHERE billing_origin_product = 'JOBS' AND NOT coalesce(product_features.is_serverless, false) AND usage_metadata.job_id IS NOT NULL
  GROUP BY ALL
),
cand AS (
  SELECT c.*, coalesce(cc.job_id, j.job_id) AS job_id, coalesce(cc.custo_dbu_usd, 0) AS custo_dbu_usd, coalesce(cc.dias, 0) AS dias
  FROM cl c
  LEFT JOIN cc ON cc.workspace_id = c.workspace_id AND cc.cluster_id = c.cluster_id
  LEFT JOIN jc j ON c.cluster_source = 'JOB' AND j.workspace_id = c.workspace_id AND j.cluster_id = c.cluster_id
  LEFT ANTI JOIN streaming st ON st.workspace_id = c.workspace_id AND st.cluster_id = c.cluster_id
  WHERE (cc.cluster_id IS NOT NULL OR j.job_id IS NOT NULL)
    AND c.workers_max > 0
    AND c.cluster_source IN ('JOB', 'UI', 'API')
    AND (c.availability IN ('ON_DEMAND', 'ON_DEMAND_AZURE', 'ON_DEMAND_GCP')
         OR c.first_on_demand > c.workers_max)
),
nt AS (
  SELECT n.workspace_id, n.cluster_id,
         sum(CASE WHEN n.driver THEN timestampdiff(SECOND, n.start_time, n.end_time) ELSE 0 END) / 3600 AS horas,
         sum(CASE WHEN NOT n.driver THEN timestampdiff(SECOND, n.start_time, n.end_time) ELSE 0 END) / 3600 AS horas_workers
  FROM {{ s.node_timeline }} n
  WHERE n.start_time >= date_sub(current_date(), :dias)
    AND array_contains(split(:workspaces, ','), n.workspace_id)
    AND n.cluster_id IN (SELECT cluster_id FROM cand)
  GROUP BY ALL
),
jb AS (
  SELECT workspace_id, job_id, name, trigger_type, deployment.kind AS deployment_kind
  FROM {{ s.jobs }}
  WHERE array_contains(split(:workspaces, ','), workspace_id)
  QUALIFY row_number() OVER (PARTITION BY workspace_id, job_id ORDER BY change_time DESC) = 1
),
cont AS (       -- clusters que rodaram tarefas de job contínuo no período
  SELECT DISTINCT t.workspace_id, t.cluster_id
  FROM jc t
  JOIN jb j ON j.workspace_id = t.workspace_id AND j.job_id = t.job_id AND j.trigger_type = 'CONTINUOUS'
),
por_cluster AS (
  SELECT c.workspace_id, CASE WHEN c.cluster_source = 'JOB' THEN 'job' ELSE 'cluster' END AS objeto_tipo,
         coalesce(CASE WHEN c.cluster_source = 'JOB' THEN c.job_id END, c.cluster_id) AS objeto_id,
         c.cluster_id, c.cluster_name, c.cluster_source, c.worker_node_type, c.availability, c.first_on_demand, c.workers_max,
         c.workers_min, c.owned_by, c.tags, c.dias, c.custo_dbu_usd, coalesce(n.horas, 0) AS horas,
         coalesce(n.horas_workers, 0) AS horas_workers, k.cluster_id IS NOT NULL AS continuo
  FROM cand c
  LEFT JOIN nt n ON n.workspace_id = c.workspace_id AND n.cluster_id = c.cluster_id
  LEFT JOIN cont k ON k.workspace_id = c.workspace_id AND k.cluster_id = c.cluster_id
)
-- Job clusters são um por execução: agrega por job.
SELECT p.workspace_id, p.objeto_tipo, p.objeto_id, max(p.cluster_name) AS exemplo_cluster, max(p.worker_node_type) AS worker_node_type,
       max(p.availability) AS availability, max(p.first_on_demand) AS first_on_demand, max(p.workers_max) AS workers_max,
       max(p.workers_min) AS workers_min, max(p.owned_by) AS owned_by, first(p.tags, true) AS tags, count(*) AS clusters,
       slice(collect_list(p.cluster_id), 1, 50) AS cluster_ids, greatest(sum(p.dias), coalesce(max(q.dias), 0)) AS cluster_dias,
       round(greatest(sum(p.custo_dbu_usd), coalesce(max(q.custo_dbu_usd), 0)), 2) AS custo_dbu_usd,
       round(sum(p.horas), 1) AS horas, round(sum(p.horas_workers), 1) AS horas_workers, max(p.continuo) AS continuo,
       max(j.name) AS job_nome, max(j.trigger_type) AS trigger_type, max(j.deployment_kind) AS deployment_kind
FROM por_cluster p
LEFT JOIN jb j ON p.objeto_tipo = 'job' AND j.workspace_id = p.workspace_id AND j.job_id = p.objeto_id
LEFT JOIN cj q ON p.objeto_tipo = 'job' AND q.workspace_id = p.workspace_id AND q.job_id = p.objeto_id
GROUP BY p.workspace_id, p.objeto_tipo, p.objeto_id
HAVING greatest(sum(p.custo_dbu_usd), coalesce(max(q.custo_dbu_usd), 0)) >= :custo_minimo_usd
ORDER BY custo_dbu_usd DESC
