-- Volume das fontes por workspace, para o tempo estimado da análise: linhas de billing nos últimos 30 dias e
-- linhas de audit no último dia completo (o audit é a maior system table e a que mais pesa nas consultas).
-- Eventos do Unity Catalog chegam com workspace_id = '0': o workspace de origem fica em request_params.
SELECT ws AS workspace_id, sum(billing) AS billing, sum(audit) AS audit
FROM (
  SELECT workspace_id AS ws, count(*) AS billing, 0 AS audit
  FROM {{ s.billing_usage }}
  WHERE usage_date >= date_sub(current_date(), 30)
  GROUP BY 1
  UNION ALL
  SELECT coalesce(nullif(workspace_id, '0'), request_params['workspace_id']) AS ws, 0 AS billing, count(*) AS audit
  FROM {{ s.audit }}
  WHERE event_date = date_sub(current_date(), 1)
  GROUP BY 1
)
WHERE ws IS NOT NULL
GROUP BY 1
