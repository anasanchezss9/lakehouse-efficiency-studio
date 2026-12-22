-- C09, passo 1 (barato, só billing): custo de Data Classification por workspace e catálogo no período e
-- há quantos dias começou. Decide se o passo 2 (eventos do Unity Catalog no audit, a parte cara) roda,
-- em quais workspaces e a partir de qual data.
WITH {{ custo }}
SELECT workspace_id, usage_metadata.catalog_id AS catalog_id, round(sum(custo_lista_usd), 2) AS custo_usd,
       count(DISTINCT usage_date) AS dias, datediff(current_date(), min(usage_date)) AS dias_desde_inicio
FROM custo
WHERE billing_origin_product = 'DATA_CLASSIFICATION'
GROUP BY ALL
ORDER BY custo_usd DESC
