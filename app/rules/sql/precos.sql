-- Preços de lista vigentes por DBU da cloud analisada, usados nas razões Jobs ÷ All-Purpose.
SELECT sku_name, cloud, pricing.effective_list.default AS preco_usd
FROM {{ s.list_prices }}
WHERE price_end_time IS NULL
  AND currency_code = 'USD'
  AND usage_unit = 'DBU'
  AND upper(cloud) = upper(:cloud)
