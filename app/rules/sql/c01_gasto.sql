-- C01 e visão geral: gasto do período por workspace e SKU.
WITH {{ custo }}
SELECT workspace_id, sku_name, billing_origin_product,
       round(sum(usage_quantity), 2)   AS dbus,
       round(sum(custo_lista_usd), 2)  AS custo_usd,
       count(DISTINCT usage_date)      AS dias
FROM custo
GROUP BY ALL
