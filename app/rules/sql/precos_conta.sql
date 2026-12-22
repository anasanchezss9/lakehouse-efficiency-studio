-- Preço do contrato (system.billing.account_prices) contra o preço de lista no uso do período: o
-- desconto efetivo substitui o parâmetro `desconto` quando a conta tiver preços de contrato.
SELECT round(sum(u.usage_quantity * lp.pricing.effective_list.default), 4) AS lista_usd,
       round(sum(CASE WHEN ap.sku_name IS NOT NULL THEN u.usage_quantity * lp.pricing.effective_list.default END), 4) AS lista_coberta_usd,
       round(sum(u.usage_quantity * ap.pricing.default), 4) AS contrato_usd,
       count(ap.sku_name) AS linhas_contrato, count(DISTINCT ap.sku_name) AS skus_contrato
FROM {{ s.billing_usage }} u
JOIN {{ s.list_prices }} lp
  ON u.sku_name = lp.sku_name AND u.cloud = lp.cloud AND u.usage_unit = lp.usage_unit AND lp.currency_code = 'USD'
 AND u.usage_end_time >= lp.price_start_time AND (lp.price_end_time IS NULL OR u.usage_end_time < lp.price_end_time)
LEFT JOIN {{ s.account_prices }} ap
  ON u.sku_name = ap.sku_name AND u.cloud = ap.cloud AND u.usage_unit = ap.usage_unit AND ap.currency_code = 'USD'
 AND u.usage_end_time >= ap.price_start_time AND (ap.price_end_time IS NULL OR u.usage_end_time < ap.price_end_time)
WHERE u.usage_date >= date_sub(current_date(), :dias)
  AND array_contains(split(:workspaces, ','), u.workspace_id)
