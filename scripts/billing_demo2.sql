-- Demo 2 (Photon): custo medido por execução, antes e depois de ligar o Photon.
-- DBU e custo de lista vêm de system.billing.usage + system.billing.list_prices; o billing chega
-- com algumas horas de atraso. A VM (EC2) não aparece aqui: é cobrada pela AWS.
--
-- Pares de execuções em 24/11/2026 (mesma consulta, mesmos dados, r5d.xlarge × 3 on-demand):
--   par 1 (job 91381421545657):  104329827620399 padrão · 73401610210333 Photon
--   par 2 (job 359691295000015): 282258200861002 padrão · 305367436174643 Photon  (o do vídeo atual)
WITH execucoes AS (
  SELECT * FROM VALUES
    ('par 1', 'padrao', '104329827620399'), ('par 1', 'photon', '73401610210333'),
    ('par 2', 'padrao', '282258200861002'), ('par 2', 'photon', '305367436174643')
    AS t(par, execucao, run_id)
),
uso AS (
  SELECT u.usage_metadata.job_run_id AS run_id, u.sku_name, u.usage_quantity AS dbu,
         coalesce(u.product_features.is_photon, false) OR u.sku_name ILIKE '%PHOTON%' AS photon,
         u.usage_quantity * p.pricing.effective_list.default AS custo_lista_usd
  FROM system.billing.usage u
  LEFT JOIN system.billing.list_prices p
    ON p.sku_name = u.sku_name AND p.cloud = u.cloud AND u.usage_unit = p.usage_unit
   AND u.usage_end_time >= p.price_start_time AND (p.price_end_time IS NULL OR u.usage_end_time < p.price_end_time)
  WHERE u.usage_date >= DATE'2026-11-24'
    AND u.usage_metadata.job_run_id IN (SELECT run_id FROM execucoes)
)
SELECT e.par, e.execucao, e.run_id,
       max(u.photon) AS photon_no_billing, collect_set(u.sku_name) AS skus,
       round(sum(u.dbu), 4) AS dbu, round(sum(u.custo_lista_usd), 4) AS custo_lista_usd,
       round(sum(u.custo_lista_usd) * 5.4, 2) AS custo_lista_brl,
       count(u.run_id) > 0 AS billing_chegou
FROM execucoes e LEFT JOIN uso u ON u.run_id = e.run_id
GROUP BY e.par, e.execucao, e.run_id
ORDER BY e.par, e.execucao
