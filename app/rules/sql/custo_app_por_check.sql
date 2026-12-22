-- Tempo e bytes por check nas consultas do SP do app no período: cada SQL de regra começa com o comentário
-- "-- Cxx", que identifica o check. Base da projeção por check e da recomendação do check mais pesado.
SELECT coalesce(regexp_extract(statement_text, '^--[ ]*(C[0-9]+)', 1), '') AS check_id,
       count(*)                                     AS consultas,
       coalesce(sum(total_task_duration_ms), 0) / 1000 AS task_s,
       coalesce(sum(total_duration_ms), 0) / 1000      AS dur_s,
       coalesce(sum(read_bytes), 0)                    AS bytes
FROM {{ s.query_history }}
WHERE start_time >= date_sub(current_date(), :dias)
  AND compute.warehouse_id = :warehouse
  AND (executed_by = :sp OR executed_as = :sp)
GROUP BY 1
ORDER BY task_s DESC
