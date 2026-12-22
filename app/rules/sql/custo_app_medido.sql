-- Custo medido do próprio app no período, por componente: compute do app (Apps), IA (chamadas do SP do app
-- ao endpoint configurado), jobs do bundle e o SQL Warehouse inteiro (a parte do app sai, no Python, da
-- proporção das consultas do SP do app no system.query.history). Preço de lista e, quando a conta tiver,
-- o do contrato (account_prices); o desconto e o câmbio entram no Python.
WITH jobs_app AS (
  SELECT DISTINCT job_id
  FROM {{ s.jobs }}
  WHERE array_contains(split(:jobs, ','), name)
    AND (:workspace = '' OR workspace_id = :workspace)
),
u AS (
  SELECT CASE
           WHEN u.billing_origin_product = 'APPS'
                AND (u.usage_metadata.app_name = :app OR u.usage_metadata.app_id = :sp) THEN 'app'
           WHEN u.usage_metadata.endpoint_name = :endpoint AND u.identity_metadata.run_as = :sp THEN 'ia'
           WHEN u.usage_metadata.job_id IN (SELECT job_id FROM jobs_app) THEN 'jobs'
           WHEN u.usage_metadata.warehouse_id = :warehouse AND u.billing_origin_product = 'SQL' THEN 'warehouse'
         END AS componente,
         u.*
  FROM {{ s.billing_usage }} u
  WHERE u.usage_date >= date_sub(current_date(), :dias)
    AND (:workspace = '' OR u.workspace_id = :workspace)
)
SELECT u.componente, u.sku_name, u.usage_unit,
       round(sum(u.usage_quantity), 6)                                       AS quantidade,
       round(sum(u.usage_quantity * lp.pricing.effective_list.default), 6)   AS usd_lista,
       round(sum(u.usage_quantity * ap.pricing.default), 6)                  AS usd_contrato,
       count(ap.sku_name)                                                    AS linhas_contrato,
       count(*)                                                              AS linhas,
       count(DISTINCT date_trunc('HOUR', u.usage_start_time))                AS horas_com_uso,
       min(u.usage_date)                                                     AS primeiro_dia,
       max(u.usage_date)                                                     AS ultimo_dia,
       max(u.product_features.apps.compute_size)                             AS tamanho_app
FROM u
JOIN {{ s.list_prices }} lp
  ON u.sku_name = lp.sku_name AND u.cloud = lp.cloud AND u.usage_unit = lp.usage_unit AND lp.currency_code = 'USD'
 AND u.usage_end_time >= lp.price_start_time AND (lp.price_end_time IS NULL OR u.usage_end_time < lp.price_end_time)
LEFT JOIN {{ s.account_prices }} ap
  ON u.sku_name = ap.sku_name AND u.cloud = ap.cloud AND u.usage_unit = ap.usage_unit AND ap.currency_code = 'USD'
 AND u.usage_end_time >= ap.price_start_time AND (ap.price_end_time IS NULL OR u.usage_end_time < ap.price_end_time)
WHERE u.componente IS NOT NULL
GROUP BY ALL
