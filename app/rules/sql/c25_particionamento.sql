-- C25: tabelas particionadas com arquivos pequenos ou pequenas demais para particionar, candidatas a
-- Liquid Clustering. Colunas de partição pelo information_schema; tamanho e arquivos pelo
-- table_metrics_history (managed). Ordena pelo quanto a tabela é lida (linhagem). O
-- information_schema.columns cobre o metastore inteiro: o filtro pelos catálogos que os workspaces do
-- escopo leem ou escrevem (linhagem) reduz a varredura.
WITH catalogos AS (
  SELECT DISTINCT split(coalesce(source_table_full_name, target_table_full_name), '[.]')[0] AS catalogo
  FROM {{ s.table_lineage }}
  WHERE event_date >= date_sub(current_date(), :dias) AND coalesce(source_table_full_name, target_table_full_name) IS NOT NULL
    AND array_contains(split(:workspaces, ','), workspace_id)
),
part AS (
  SELECT table_catalog, table_schema, table_name, collect_list(column_name) AS colunas_particao
  FROM {{ s.information_schema_columns }}
  WHERE partition_index IS NOT NULL AND table_catalog NOT IN ('system', 'samples', '__databricks_internal')
    AND table_catalog IN (SELECT catalogo FROM catalogos)
  GROUP BY ALL
),
met AS (
  SELECT catalog_name, schema_name, table_name, max_by(active_bytes, snapshot_date) AS bytes,
         max_by(active_files, snapshot_date) AS arquivos
  FROM {{ s.table_metrics_history }}
  WHERE snapshot_date >= date_sub(current_date(), 7)
  GROUP BY ALL
),
leituras AS (
  SELECT source_table_full_name AS tabela, count(DISTINCT event_id) AS leituras
  FROM {{ s.table_lineage }}
  WHERE event_date >= date_sub(current_date(), :dias) AND source_table_full_name IS NOT NULL
    AND array_contains(split(:workspaces, ','), workspace_id)
  GROUP BY 1
)
SELECT p.table_catalog || '.' || p.table_schema || '.' || p.table_name AS tabela, p.colunas_particao,
       round(m.bytes / 1e9, 2) AS gb, m.arquivos,
       round(m.bytes / nullif(m.arquivos, 0) / 1e6, 1) AS mb_por_arquivo,
       coalesce(l.leituras, 0) AS leituras
FROM part p
JOIN met m ON m.catalog_name = p.table_catalog AND m.schema_name = p.table_schema AND m.table_name = p.table_name
LEFT JOIN leituras l ON l.tabela = p.table_catalog || '.' || p.table_schema || '.' || p.table_name
WHERE m.bytes / nullif(m.arquivos, 0) < :mb_por_arquivo_max * 1e6 OR m.bytes < :gb_min_particionar * 1e9
ORDER BY leituras DESC, gb DESC
LIMIT :limite
