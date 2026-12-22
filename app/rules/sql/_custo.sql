custo AS (
  -- Base de custo: preço de lista em USD pelas chaves completas de list_prices.
  -- O desconto contratual e o câmbio entram no Python.
  SELECT u.workspace_id, u.usage_date, u.sku_name, u.billing_origin_product,
         u.usage_metadata, u.custom_tags, u.usage_quantity, u.product_features, u.identity_metadata,
         u.usage_quantity * lp.pricing.effective_list.default AS custo_lista_usd
  FROM {{ s.billing_usage }} u
  JOIN {{ s.list_prices }} lp
    ON  u.sku_name   = lp.sku_name
    AND u.cloud      = lp.cloud
    AND u.usage_unit = lp.usage_unit
    AND lp.currency_code = 'USD'
    AND u.usage_end_time >= lp.price_start_time
    AND (lp.price_end_time IS NULL OR u.usage_end_time < lp.price_end_time)
  -- Dias completos: o de hoje ainda está chegando e somaria uma data a mais ao período (até +1/dias no valor mensal).
  WHERE u.usage_date >= date_sub(current_date(), :dias) AND u.usage_date < current_date()
    AND array_contains(split(:workspaces, ','), u.workspace_id)
)
