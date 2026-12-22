-- Últimos 7 dias: custo de cada objeto (job, cluster, warehouse, pipeline) no período da análise e nos 7 dias
-- completos até ontem (o billing de hoje ainda chega). O achado mostra se o problema ainda acontece agora: um
-- cluster all-purpose que já saiu de produção há duas semanas continua no total de 90 dias, mas não na semana.
WITH {{ custo }},
por_objeto AS (
  SELECT c.workspace_id, o.tipo, o.id, c.usage_date, c.custo_lista_usd
  FROM custo c
  LATERAL VIEW inline(array(
    named_struct('tipo', 'job',       'id', c.usage_metadata.job_id),
    named_struct('tipo', 'cluster',   'id', c.usage_metadata.cluster_id),
    named_struct('tipo', 'warehouse', 'id', c.usage_metadata.warehouse_id),
    named_struct('tipo', 'pipeline',  'id', c.usage_metadata.dlt_pipeline_id))) o AS tipo, id
  WHERE o.id IS NOT NULL
)
SELECT workspace_id, tipo, id AS objeto_id,
       round(sum(custo_lista_usd), 4) AS custo_usd,
       round(sum(CASE WHEN usage_date >= date_sub(current_date(), 7) AND usage_date < current_date()
                      THEN custo_lista_usd ELSE 0 END), 4) AS custo_7d_usd,
       max(usage_date) AS ultimo_dia
FROM por_objeto
GROUP BY ALL
