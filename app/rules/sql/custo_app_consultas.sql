-- Consultas no SQL Warehouse do app no período: total do warehouse, as do SP do app e as de outras
-- identidades com o mesmo client_application (desenvolvimento local). A parte do app no custo do warehouse
-- é a proporção do tempo de tarefa (total_task_duration_ms) das consultas dele.
SELECT count(*)                                                                         AS consultas_total,
       coalesce(sum(total_task_duration_ms), 0) / 1000                                  AS task_s_total,
       coalesce(sum(total_duration_ms), 0) / 1000                                       AS dur_s_total,
       count_if(executed_by = :sp OR executed_as = :sp)                                 AS consultas_app,
       coalesce(sum(CASE WHEN executed_by = :sp OR executed_as = :sp THEN total_task_duration_ms END), 0) / 1000 AS task_s_app,
       coalesce(sum(CASE WHEN executed_by = :sp OR executed_as = :sp THEN total_duration_ms END), 0) / 1000      AS dur_s_app,
       coalesce(sum(CASE WHEN executed_by = :sp OR executed_as = :sp THEN read_bytes END), 0)                    AS bytes_app,
       count(DISTINCT CASE WHEN executed_by = :sp OR executed_as = :sp THEN date(start_time) END)              AS dias_app,
       count_if(client_application = :app AND NOT (executed_by <=> :sp OR executed_as <=> :sp))                 AS consultas_outros,
       coalesce(sum(CASE WHEN client_application = :app AND NOT (executed_by <=> :sp OR executed_as <=> :sp)
                         THEN total_task_duration_ms END), 0) / 1000                                            AS task_s_outros
FROM {{ s.query_history }}
WHERE start_time >= date_sub(current_date(), :dias)
  AND compute.warehouse_id = :warehouse
