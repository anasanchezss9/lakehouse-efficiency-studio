-- Volume por workspace no período, base da projeção do custo de uma análise: linhas de billing, eventos de
-- auditoria, consultas, linhagem e o nº de jobs e clusters existentes.
WITH b AS (SELECT workspace_id, count(*) AS n FROM {{ s.billing_usage }}
           WHERE usage_date >= date_sub(current_date(), :dias) GROUP BY 1),
a AS (SELECT workspace_id, count(*) AS n FROM {{ s.audit }}
      WHERE event_date >= date_sub(current_date(), :dias) GROUP BY 1),
q AS (SELECT workspace_id, count(*) AS n FROM {{ s.query_history }}
      WHERE start_time >= date_sub(current_date(), :dias) GROUP BY 1),
l AS (SELECT workspace_id, count(*) AS n FROM {{ s.table_lineage }}
      WHERE event_date >= date_sub(current_date(), :dias) GROUP BY 1),
j AS (SELECT workspace_id, count(DISTINCT job_id) AS n FROM {{ s.jobs }} WHERE delete_time IS NULL GROUP BY 1),
c AS (SELECT workspace_id, count(DISTINCT cluster_id) AS n FROM {{ s.clusters }} WHERE delete_time IS NULL GROUP BY 1),
ws AS (SELECT workspace_id FROM b UNION SELECT workspace_id FROM a UNION SELECT workspace_id FROM q
       UNION SELECT workspace_id FROM l UNION SELECT workspace_id FROM j UNION SELECT workspace_id FROM c)
SELECT ws.workspace_id,
       coalesce(b.n, 0) AS billing, coalesce(a.n, 0) AS audit, coalesce(q.n, 0) AS consultas,
       coalesce(l.n, 0) AS linhagem, coalesce(j.n, 0) AS jobs, coalesce(c.n, 0) AS clusters
FROM ws
LEFT JOIN b ON b.workspace_id = ws.workspace_id
LEFT JOIN a ON a.workspace_id = ws.workspace_id
LEFT JOIN q ON q.workspace_id = ws.workspace_id
LEFT JOIN l ON l.workspace_id = ws.workspace_id
LEFT JOIN j ON j.workspace_id = ws.workspace_id
LEFT JOIN c ON c.workspace_id = ws.workspace_id
