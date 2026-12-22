-- C45 (opcional): aplicação cliente das leituras feitas por usuário pelo SQL warehouse (query.history),
-- para nomear o consumidor que a linhagem só vê como pessoa: BI externo (Power BI, Tableau...) ou
-- integração por driver. Liga a linhagem ao query.history pelo statement_id. Sem a tabela, o C45
-- segue só com a linhagem.
WITH tabelas AS (
  SELECT DISTINCT target_table_full_name AS tabela
  FROM {{ s.table_lineage }}
  WHERE event_date >= date_sub(current_date(), :dias)
    AND array_contains(split(:workspaces, ','), workspace_id)
    AND target_table_full_name IS NOT NULL
    AND coalesce(entity_metadata.dlt_pipeline_info.dlt_pipeline_id, entity_metadata.job_info.job_id) IS NOT NULL
),
leituras AS (
  SELECT l.source_table_full_name AS tabela, l.created_by, l.statement_id
  FROM {{ s.table_lineage }} l LEFT SEMI JOIN tabelas t ON t.tabela = l.source_table_full_name
  WHERE l.event_date >= date_sub(current_date(), :dias) AND l.statement_id IS NOT NULL
    AND l.entity_type IS NULL AND l.entity_metadata.genie_space_id IS NULL
),
por_app AS (
  SELECT l.tabela, l.created_by, q.client_application AS app, count(*) AS n
  FROM leituras l
  JOIN {{ s.query_history }} q ON q.statement_id = l.statement_id
  WHERE q.start_time >= date_sub(current_date(), :dias)
  GROUP BY ALL
)
SELECT tabela, created_by, max_by(app, n) AS client_application, sum(n) AS consultas
FROM por_app
GROUP BY ALL
