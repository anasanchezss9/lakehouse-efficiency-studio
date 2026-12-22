-- C24: tabelas managed com time travel e vacuumable muito maiores que os dados ativos (MERGE inflando storage).
WITH ultimo AS (SELECT max(snapshot_date) AS d FROM {{ s.table_metrics_history }})
SELECT m.catalog_name, m.schema_name, m.table_name, m.table_owner,
       round(m.active_bytes / power(1024, 3), 1) AS gb_ativos, round(m.time_travel_bytes / power(1024, 3), 1) AS gb_time_travel,
       round(m.vacuumable_bytes / power(1024, 3), 1) AS gb_vacuumable,
       round((m.time_travel_bytes + m.vacuumable_bytes) / nullif(m.active_bytes, 0), 1) AS razao_inflado, m.active_files
FROM {{ s.table_metrics_history }} m, ultimo u
WHERE m.snapshot_date = u.d AND m.table_type IN ('MANAGED_TABLE', 'MANAGED')
  AND m.active_bytes > :gb_minimo * power(1024, 3)
  AND (m.time_travel_bytes + m.vacuumable_bytes) / nullif(m.active_bytes, 0) >= :razao_minima
