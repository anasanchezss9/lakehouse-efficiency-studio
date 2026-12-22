-- C05 (opcional): espera ociosa medida pelo histórico de consultas. Depois de cada consulta, o warehouse fica ligado
-- até a próxima ou até o auto-stop (o que vier antes). Com o auto-stop proposto, a espera é menor:
-- minutos poupados = soma de min(intervalo, auto-stop atual) − min(intervalo, auto-stop proposto). Auto-stop 0 (desligado)
-- espera o intervalo inteiro. O tempo ligado estimado é a soma das consultas com as esperas atuais.
WITH wh AS (
  SELECT workspace_id, warehouse_id, auto_stop_minutes
  FROM {{ s.warehouses }}
  WHERE array_contains(split(:workspaces, ','), workspace_id)
  QUALIFY row_number() OVER (PARTITION BY workspace_id, warehouse_id ORDER BY change_time DESC) = 1
),
q AS (
  SELECT workspace_id, compute.warehouse_id AS warehouse_id, start_time,
         timestampadd(MILLISECOND, coalesce(total_duration_ms, 0), start_time) AS fim
  FROM {{ s.query_history }}
  WHERE start_time >= date_sub(current_date(), :dias)
    AND array_contains(split(:workspaces, ','), workspace_id)
    AND compute.warehouse_id IS NOT NULL
),
intervalos AS (
  SELECT q.workspace_id, q.warehouse_id, q.start_time, q.fim,
         greatest(timestampdiff(SECOND, q.fim, lead(q.start_time) OVER (PARTITION BY q.workspace_id, q.warehouse_id ORDER BY q.start_time)), 0) / 60.0 AS gap_min
  FROM q
)
SELECT i.workspace_id, i.warehouse_id,
       round(sum(CASE WHEN coalesce(w.auto_stop_minutes, 0) = 0 THEN coalesce(i.gap_min, 0)
                      ELSE least(coalesce(i.gap_min, w.auto_stop_minutes), w.auto_stop_minutes) END
                 - least(coalesce(i.gap_min, :auto_stop_max), :auto_stop_max)), 1) AS minutos_poupados,
       round(sum(timestampdiff(SECOND, i.start_time, i.fim)) / 60.0
             + sum(CASE WHEN coalesce(w.auto_stop_minutes, 0) = 0 THEN coalesce(i.gap_min, 0)
                        ELSE least(coalesce(i.gap_min, w.auto_stop_minutes), w.auto_stop_minutes) END), 1) AS minutos_ligado_est,
       count(*) AS consultas
FROM intervalos i JOIN wh w ON w.workspace_id = i.workspace_id AND w.warehouse_id = i.warehouse_id
GROUP BY ALL
