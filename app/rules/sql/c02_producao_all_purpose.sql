-- C02: produção em all-purpose. Jobs salvos (JOB_RUN) e execuções disparadas de fora
-- (SUBMIT_RUN, orquestrador externo) cujas tarefas rodaram em cluster all-purpose.
-- Em all-purpose o billing não traz usage_metadata.job_id: a atribuição é pelo cluster. Policy e área
-- (tag de chargeback) do cluster permitem o recorte "quanto do autoatendimento em all-purpose é workflow".
-- rede_configuracao: cluster ou execução marcados como rede interna (decide job compute × serverless).
-- ultima_tarefa: fim da última tarefa de job no cluster (último estado: sem jobs há dias, já foi migrado).
WITH {{ custo }},
ap AS (
  SELECT workspace_id, cluster_id, cluster_name, owned_by, policy_id, tags[:tag_chave] AS area,
         tags[:tag_rede_privada] IS NOT NULL OR coalesce(cluster_name RLIKE :regex_rede_privada, false) AS rede_cluster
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
  GROUP BY ALL
),
tarefas AS (
  SELECT t.workspace_id, t.job_run_id, cid AS cluster_id, t.period_end_time AS fim,
         timestampdiff(SECOND, t.period_start_time, t.period_end_time) AS seg
  FROM {{ s.job_task_run_timeline }} t
  LATERAL VIEW explode(t.compute_ids) c AS cid
  WHERE t.period_start_time >= date_sub(current_date(), :dias)
    AND array_contains(split(:workspaces, ','), t.workspace_id)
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
)
SELECT ap.workspace_id, ap.cluster_id, ap.cluster_name, ap.owned_by, ap.policy_id, ap.area,
       count(DISTINCT CASE WHEN e.run_type = 'JOB_RUN'    THEN e.job_id END)      AS jobs_distintos,
       count(DISTINCT CASE WHEN e.run_type = 'JOB_RUN'    THEN t.job_run_id END)  AS execucoes_jobs,
       count(DISTINCT CASE WHEN e.run_type = 'SUBMIT_RUN' THEN t.job_run_id END)  AS execucoes_externas,
       count(DISTINCT CASE WHEN e.run_type = 'SUBMIT_RUN'
                           THEN regexp_replace(coalesce(e.run_name, 'sem_nome'), :regex_run_name, '') END) AS dags_externos,
       round(coalesce(sum(CASE WHEN e.run_type = 'JOB_RUN'    THEN t.seg END), 0) / 3600, 1) AS horas_jobs,
       round(coalesce(sum(CASE WHEN e.run_type = 'SUBMIT_RUN' THEN t.seg END), 0) / 3600, 1) AS horas_externas,
       slice(collect_set(CASE WHEN e.run_type = 'JOB_RUN' THEN e.job_id END), 1, 8)  AS exemplos_jobs,
       slice(collect_set(CASE WHEN e.run_type = 'SUBMIT_RUN'
                              THEN regexp_replace(coalesce(e.run_name, 'sem_nome'), :regex_run_name, '') END), 1, 8) AS exemplos_dags,
       round(max(h.horas_ligado), 1)    AS horas_ligado,
       max(h.dias_observados)           AS dias_observados,
       round(max(cc.custo_usd), 2)      AS custo_cluster_usd,
       max(t.fim)                       AS ultima_tarefa,
       max(ap.rede_cluster) OR max(coalesce(regexp_replace(coalesce(e.run_name, ''), :regex_run_name, '') RLIKE :regex_rede_privada, false))
                                        AS rede_configuracao
FROM tarefas t
JOIN ap          ON ap.workspace_id = t.workspace_id AND ap.cluster_id = t.cluster_id
JOIN execucoes e ON e.workspace_id = t.workspace_id AND e.run_id = t.job_run_id
LEFT JOIN horas_ligado h  ON h.workspace_id = ap.workspace_id  AND h.cluster_id = ap.cluster_id
LEFT JOIN custo_cluster cc ON cc.workspace_id = ap.workspace_id AND cc.cluster_id = ap.cluster_id
WHERE e.run_type IN ('JOB_RUN', 'SUBMIT_RUN')
GROUP BY ap.workspace_id, ap.cluster_id, ap.cluster_name, ap.owned_by, ap.policy_id, ap.area
ORDER BY custo_cluster_usd DESC NULLS LAST
