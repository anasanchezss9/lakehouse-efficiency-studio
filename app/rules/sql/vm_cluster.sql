-- Custo de VM por cluster no período (system.billing.cloud_infra_cost, quando a conta tiver): substitui
-- a estimativa preço de VM do adaptador × horas × nós.
SELECT usage_metadata.cluster_id AS cluster_id, round(sum(cost), 4) AS custo_usd
FROM {{ s.cloud_infra_cost }}
WHERE usage_date >= date_sub(current_date(), :dias) AND currency_code = 'USD'
  AND usage_metadata.cluster_id IS NOT NULL
  AND array_contains(split(:workspaces, ','), workspace_id)
GROUP BY 1
