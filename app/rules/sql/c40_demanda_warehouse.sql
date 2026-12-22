-- C40: horas com consulta em cada warehouse (query.history), para separar as horas ligadas com demanda
-- das ociosas. Opcional: sem a fonte, o C40 usa a premissa por propósito do workspace.
SELECT workspace_id, compute.warehouse_id AS warehouse_id, count(*) AS consultas,
       count(DISTINCT date_trunc('HOUR', start_time)) AS horas_com_demanda
FROM {{ s.query_history }}
WHERE start_time >= date_sub(current_date(), :dias) AND start_time < current_date()
  AND compute.type = 'WAREHOUSE' AND array_contains(split(:workspaces, ','), workspace_id)
GROUP BY ALL
