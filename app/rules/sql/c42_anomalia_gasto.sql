-- C42: picos de gasto. Custo diário por workspace e produto nos últimos :janela dias contra a base dos dias anteriores
-- do período. A base conta os dias sem custo como zero (desde o primeiro dia em que o produto apareceu) e compara com o
-- mesmo dia da semana quando há semanas suficientes: um job semanal não vira "produto novo" nem pico toda semana.
-- Produto novo sem base entra se passar do mínimo. Só alerta: o custo acima da base é custo em risco, não economia.
WITH {{ custo }},
d AS (
  SELECT workspace_id, billing_origin_product AS produto, usage_date, sum(custo_lista_usd) AS custo_usd
  FROM custo WHERE usage_date < current_date() GROUP BY ALL
),
primeiro AS (SELECT workspace_id, produto, min(usage_date) AS desde FROM d GROUP BY ALL),
datas AS (SELECT explode(sequence(date_sub(current_date(), :dias), date_sub(current_date(), 1))) AS usage_date),
grade AS (
  SELECT p.workspace_id, p.produto, x.usage_date, coalesce(d.custo_usd, 0) AS custo_usd
  FROM primeiro p
  JOIN datas x ON x.usage_date >= p.desde
  LEFT JOIN d ON d.workspace_id = p.workspace_id AND d.produto = p.produto AND d.usage_date = x.usage_date
),
hist AS (SELECT * FROM grade WHERE usage_date < date_sub(current_date(), :janela)),
base_todos AS (
  SELECT workspace_id, produto, avg(custo_usd) AS media, stddev(custo_usd) AS dp, count(*) AS dias_base
  FROM hist GROUP BY ALL
),
base_semana AS (
  SELECT workspace_id, produto, dayofweek(usage_date) AS dia_semana, avg(custo_usd) AS media, stddev(custo_usd) AS dp,
         count(*) AS semanas
  FROM hist GROUP BY ALL
),
rec AS (SELECT * FROM grade WHERE usage_date >= date_sub(current_date(), :janela) AND custo_usd > 0),
cmp AS (
  SELECT r.*, t.dias_base,
         CASE WHEN s.semanas >= 3 THEN s.media ELSE t.media END AS media,
         CASE WHEN s.semanas >= 3 THEN s.dp ELSE t.dp END AS dp,
         s.semanas >= 3 AS mesmo_dia_semana
  FROM rec r
  LEFT JOIN base_todos t ON t.workspace_id = r.workspace_id AND t.produto = r.produto
  LEFT JOIN base_semana s ON s.workspace_id = r.workspace_id AND s.produto = r.produto AND s.dia_semana = dayofweek(r.usage_date)
)
SELECT workspace_id, produto, usage_date, round(custo_usd, 2) AS custo_dia_usd,
       round(media, 2) AS media_base_usd, coalesce(dias_base, 0) AS dias_base, coalesce(mesmo_dia_semana, false) AS mesmo_dia_semana,
       round(custo_usd / nullif(media, 0), 1) AS razao,
       round((custo_usd - media) / nullif(dp, 0), 1) AS desvios,
       CASE WHEN media IS NULL OR dias_base < :dias_base_min THEN 'novo' ELSE 'pico' END AS tipo
FROM cmp
WHERE custo_usd >= :custo_dia_min_usd
  AND (media IS NULL OR dias_base < :dias_base_min
       OR (custo_usd >= :fator * media AND custo_usd - media >= :desvios_min * coalesce(dp, 0)))
ORDER BY custo_usd - coalesce(media, 0) DESC
