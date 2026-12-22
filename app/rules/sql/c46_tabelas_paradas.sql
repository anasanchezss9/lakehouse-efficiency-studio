-- C46: tabelas paradas. Tabelas do metastore sem nenhuma escrita e nenhuma leitura na linhagem (de qualquer workspace,
-- inclusive por view) em :janela dias, e sem alteração no information_schema nesse tempo. O custo é só de storage
-- (o C08 cobre a tabela que ainda é escrita e ninguém lê, com o custo de compute do produtor). O tamanho vem da última
-- foto de cada tabela em system.storage.table_metrics_history nos 7 dias até a foto mais recente (a do dia sai aos poucos);
-- tabela externa não tem métrica e fica sem tamanho. Ficam de fora objetos internos (pipelines, índices vetoriais,
-- tabelas sincronizadas e materializações, com nome iniciado por __), tabelas federadas (FOREIGN: o dado não está no
-- storage do metastore) e clones rasos (o storage é da origem).
WITH tab AS (
  SELECT concat_ws('.', table_catalog, table_schema, table_name) AS tabela, table_catalog, table_schema, table_name,
         table_type, table_owner, last_altered, data_source_format
  FROM {{ s.information_schema_tables }}
  WHERE table_catalog NOT IN ('system', 'samples', 'hive_metastore') AND table_catalog NOT LIKE '\\_\\_databricks\\_internal%'
    AND table_schema <> 'information_schema'
    AND upper(table_type) IN ('MANAGED', 'MANAGED_TABLE', 'EXTERNAL', 'EXTERNAL_TABLE')
    AND table_name NOT LIKE '\\_\\_%' AND table_name NOT LIKE 'event\\_log\\_%'
    AND (last_altered IS NULL OR last_altered < date_sub(current_date(), :janela))
),
uso AS (
  SELECT tabela, max(evento) AS ultimo_uso FROM (
    SELECT source_table_full_name AS tabela, event_time AS evento
    FROM {{ s.table_lineage }} WHERE event_date >= date_sub(current_date(), :janela) AND source_table_full_name IS NOT NULL
    UNION ALL
    SELECT target_table_full_name, event_time
    FROM {{ s.table_lineage }} WHERE event_date >= date_sub(current_date(), :janela) AND target_table_full_name IS NOT NULL
  ) GROUP BY 1
),
tam AS (
  SELECT concat_ws('.', catalog_name, schema_name, table_name) AS tabela,
         max_by(coalesce(active_bytes, 0) + coalesce(time_travel_bytes, 0) + coalesce(vacuumable_bytes, 0), snapshot_date)
           / power(1024, 3) AS gb
  FROM {{ s.table_metrics_history }}
  WHERE snapshot_date >= (SELECT date_sub(max(snapshot_date), 7) FROM {{ s.table_metrics_history }})
  GROUP BY 1
)
SELECT t.tabela, t.table_catalog, t.table_schema, t.table_type, t.table_owner, t.last_altered, t.data_source_format,
       round(z.gb, 2) AS gb, count(*) OVER () AS total_paradas, round(sum(z.gb) OVER (), 1) AS gb_total_paradas
FROM tab t
LEFT ANTI JOIN uso u ON u.tabela = t.tabela
LEFT JOIN tam z ON z.tabela = t.tabela
WHERE z.gb IS NULL OR z.gb >= :gb_minimo
ORDER BY z.gb DESC NULLS LAST
LIMIT :max_tabelas
