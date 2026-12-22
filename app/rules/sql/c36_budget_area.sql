-- C36: gasto do mês corrente por área (tag de chargeback), para comparar com o orçamento da
-- instalação (no Python, com desconto e câmbio) e projetar até o fim do mês, e o gasto serverless
-- sem budget policy (não aparece por área). Mês corrente até ontem, independente do período da análise.
WITH custo_mes AS (
  SELECT u.workspace_id, u.custom_tags, u.usage_metadata, u.product_features,
         u.usage_quantity * lp.pricing.effective_list.default AS custo_lista_usd
  FROM {{ s.billing_usage }} u
  JOIN {{ s.list_prices }} lp
    ON u.sku_name = lp.sku_name AND u.cloud = lp.cloud AND u.usage_unit = lp.usage_unit AND lp.currency_code = 'USD'
   AND u.usage_end_time >= lp.price_start_time AND (lp.price_end_time IS NULL OR u.usage_end_time < lp.price_end_time)
  WHERE u.usage_date >= trunc(date_sub(current_date(), 1), 'MM') AND u.usage_date < current_date()
    AND array_contains(split(:workspaces, ','), u.workspace_id)
),
por_ws AS (
  SELECT coalesce(custom_tags[:tag_chave], '(sem tag)') AS area, workspace_id,
         sum(custo_lista_usd) AS mtd_usd,
         sum(CASE WHEN coalesce(product_features.is_serverless, false) THEN custo_lista_usd END) AS mtd_serverless_usd,
         sum(CASE WHEN coalesce(product_features.is_serverless, false) AND usage_metadata.budget_policy_id IS NULL
                  THEN custo_lista_usd END) AS serverless_sem_policy_usd
  FROM custo_mes GROUP BY ALL
)
SELECT area, max_by(workspace_id, mtd_usd) AS workspace_principal, count(DISTINCT workspace_id) AS workspaces,
       round(sum(mtd_usd), 2) AS mtd_usd, round(sum(mtd_serverless_usd), 2) AS mtd_serverless_usd,
       round(sum(serverless_sem_policy_usd), 2) AS serverless_sem_policy_usd,
       day(date_sub(current_date(), 1)) AS dias_decorridos, day(last_day(date_sub(current_date(), 1))) AS dias_mes
FROM por_ws
GROUP BY area
ORDER BY mtd_usd DESC NULLS LAST
