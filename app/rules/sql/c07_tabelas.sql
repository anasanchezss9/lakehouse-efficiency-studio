-- C07/C08: uso de tabelas pela linhagem. Escritas x leituras por tabela, com o produtor
-- (job, pipeline ou notebook), consumidores e o custo do produtor no período.
-- :janela (padrão 90 dias) mede "escrita sem leitura"; :dias é o período do scan.
-- Escritas contam por execução do produtor (um MERGE com 3 fontes é uma escrita, não 3). Leituras contam de
-- QUALQUER workspace e também por view (direct_access = false: a tabela-base lida por uma view está sendo lida).
{% from "_internas.sql" import nao_interna %}
WITH {{ custo }},
lin AS (
  SELECT *
  FROM {{ s.table_lineage }}
  WHERE event_date >= date_sub(current_date(), :janela)
    AND array_contains(split(:workspaces, ','), workspace_id)
),
escritas AS (
  SELECT target_table_full_name AS tabela,
         first(workspace_id) AS workspace_id,
         max_by(CASE WHEN entity_metadata.dlt_pipeline_info.dlt_pipeline_id IS NOT NULL THEN 'PIPELINE'
                     WHEN entity_metadata.job_info.job_id IS NOT NULL                 THEN 'JOB'
                     ELSE coalesce(entity_type, 'AD_HOC') END, event_time)            AS produtor_tipo,
         max_by(coalesce(entity_metadata.dlt_pipeline_info.dlt_pipeline_id,
                         entity_metadata.job_info.job_id,
                         entity_metadata.notebook_id), event_time)                    AS produtor_id,
         count(DISTINCT coalesce(entity_metadata.job_info.job_run_id, entity_run_id, event_id)) AS escritas_janela,
         count(DISTINCT CASE WHEN event_date >= date_sub(current_date(), :dias)
                             THEN coalesce(entity_metadata.job_info.job_run_id, entity_run_id, event_id) END) AS escritas_periodo,
         count(DISTINCT event_date)                                                   AS dias_com_escrita,
         max(event_time)                                                              AS ultima_escrita
  FROM lin
  WHERE target_table_full_name IS NOT NULL AND {{ nao_interna('target_table_full_name') }}
  GROUP BY 1
),
lin_leituras AS (
  SELECT l.*
  FROM {{ s.table_lineage }} l
  LEFT SEMI JOIN escritas e ON e.tabela = l.source_table_full_name
  WHERE l.event_date >= date_sub(current_date(), :janela)
),
leituras AS (
  SELECT source_table_full_name AS tabela,
         count(DISTINCT event_id)                                                     AS leituras_janela,
         count(DISTINCT CASE WHEN event_date >= date_sub(current_date(), :dias) THEN event_id END) AS leituras_periodo,
         count(DISTINCT created_by)                                                   AS leitores_distintos,
         count(DISTINCT coalesce(entity_metadata.dashboard_id, entity_metadata.sql_query_id,
                                 entity_metadata.genie_space_id))                     AS ativos_bi_e_genie,
         count(DISTINCT coalesce(entity_metadata.dlt_pipeline_info.dlt_pipeline_id,
                                 entity_metadata.job_info.job_id))                    AS pipelines_consumidores,
         max(event_time)                                                              AS ultima_leitura,
         count(DISTINCT CASE WHEN NOT coalesce(direct_access, true) THEN event_id END) AS leituras_por_view
  FROM lin_leituras
  WHERE source_table_full_name IS NOT NULL
    AND coalesce(target_table_full_name, '') <> source_table_full_name
  GROUP BY 1
),
custo_direto AS (            -- job compute, serverless e pipelines: atribuição pelo billing
  SELECT coalesce(usage_metadata.dlt_pipeline_id, usage_metadata.job_id) AS produtor_id,
         sum(custo_lista_usd) AS custo_usd
  FROM custo
  WHERE coalesce(usage_metadata.dlt_pipeline_id, usage_metadata.job_id) IS NOT NULL
  GROUP BY 1
),
tarefas_cluster AS (         -- all-purpose: o billing não traz job_id; rateio por horas de tarefa
  SELECT t.workspace_id, t.job_id AS produtor_id, cid AS cluster_id,
         sum(timestampdiff(SECOND, t.period_start_time, t.period_end_time)) / 3600 AS horas
  FROM {{ s.job_task_run_timeline }} t
  LATERAL VIEW explode(t.compute_ids) c AS cid
  WHERE t.period_start_time >= date_sub(current_date(), :dias)
    AND array_contains(split(:workspaces, ','), t.workspace_id)
  GROUP BY ALL
),
ligado AS (
  SELECT workspace_id, cluster_id, sum(timestampdiff(SECOND, start_time, end_time)) / 3600 AS horas
  FROM {{ s.node_timeline }}
  WHERE driver
    AND start_time >= date_sub(current_date(), :dias)
    AND array_contains(split(:workspaces, ','), workspace_id)
  GROUP BY ALL
),
custo_ap AS (
  SELECT workspace_id, usage_metadata.cluster_id AS cluster_id, sum(custo_lista_usd) AS custo_usd
  FROM custo
  WHERE sku_name ILIKE '%ALL_PURPOSE%'
  GROUP BY ALL
),
-- Rateio do all-purpose pela fração das horas de tarefa no cluster, dividida pelo maior entre as horas ligado e a
-- soma das horas de tarefa de todos os jobs ali: com tarefas sobrepostas, a soma das parcelas não passa do custo.
rateio_ap AS (
  SELECT tc.produtor_id, sum(a.custo_usd * tc.horas / nullif(greatest(l.horas, tc.horas_tarefas_cluster), 0)) AS custo_usd
  FROM (SELECT *, sum(horas) OVER (PARTITION BY workspace_id, cluster_id) AS horas_tarefas_cluster FROM tarefas_cluster) tc
  JOIN custo_ap a ON a.workspace_id = tc.workspace_id AND a.cluster_id = tc.cluster_id
  JOIN ligado l   ON l.workspace_id = tc.workspace_id AND l.cluster_id = tc.cluster_id
  GROUP BY 1
),
custo_prod AS (
  SELECT coalesce(d.produtor_id, r.produtor_id) AS produtor_id,
         coalesce(d.custo_usd, 0) + coalesce(r.custo_usd, 0) AS custo_usd,
         coalesce(r.custo_usd, 0) AS custo_ap_usd
  FROM custo_direto d
  FULL OUTER JOIN rateio_ap r ON r.produtor_id = d.produtor_id
),
nomes AS (
  SELECT id, first(name) AS name, first(tipo) AS tipo FROM (
    SELECT job_id AS id, name, 'JOB' AS tipo FROM {{ s.jobs }}
    WHERE array_contains(split(:workspaces, ','), workspace_id)
    QUALIFY row_number() OVER (PARTITION BY workspace_id, job_id ORDER BY change_time DESC) = 1
    UNION ALL
    SELECT pipeline_id, name, 'PIPELINE' FROM {{ s.pipelines }}
    WHERE array_contains(split(:workspaces, ','), workspace_id)
    QUALIFY row_number() OVER (PARTITION BY workspace_id, pipeline_id ORDER BY change_time DESC) = 1
  ) GROUP BY id
)
SELECT e.tabela, e.workspace_id, e.produtor_tipo, e.produtor_id, n.name AS produtor_nome,
       e.escritas_janela, e.escritas_periodo, e.dias_com_escrita, e.ultima_escrita,
       coalesce(l.leituras_janela, 0)  AS leituras_janela,
       coalesce(l.leituras_periodo, 0) AS leituras_periodo,
       coalesce(l.leitores_distintos, 0) AS leitores_distintos,
       coalesce(l.ativos_bi_e_genie, 0)  AS ativos_bi_e_genie,
       coalesce(l.pipelines_consumidores, 0) AS pipelines_consumidores,
       l.ultima_leitura, coalesce(l.leituras_por_view, 0) AS leituras_por_view,
       round(cp.custo_usd, 2) AS custo_produtor_usd,
       round(cp.custo_ap_usd, 2) AS custo_produtor_ap_usd,
       count(*) OVER (PARTITION BY e.produtor_id) AS tabelas_do_produtor
FROM escritas e
LEFT JOIN leituras l  ON l.tabela = e.tabela
LEFT JOIN nomes n     ON n.id = e.produtor_id
LEFT JOIN custo_prod cp ON cp.produtor_id = e.produtor_id
