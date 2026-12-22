-- C04: clusters com CPU baixa (rightsizing). Inclui o driver quando a fonte só traz o driver.
-- Clusters com sinal de streaming ficam de fora (_streaming.sql); o swap vem de c04_memoria.sql (opcional).
WITH {{ custo }}, {{ streaming }},
cpu AS (
  SELECT workspace_id, cluster_id,
         avg(cpu_user_percent + cpu_system_percent)                   AS cpu_media,
         percentile(cpu_user_percent + cpu_system_percent, 0.95)       AS cpu_p95,
         avg(mem_used_percent)                                         AS mem_media,
         coalesce(percentile(mem_used_percent, 0.95) FILTER (WHERE NOT driver),
                  percentile(mem_used_percent, 0.95))                  AS mem_p95,
         count(*)                                                      AS amostras,
         count(DISTINCT date(start_time))                              AS dias
  FROM {{ s.node_timeline }}
  WHERE start_time >= date_sub(current_date(), :dias)
    AND array_contains(split(:workspaces, ','), workspace_id)
  GROUP BY ALL
),
cl AS (
  SELECT workspace_id, cluster_id, cluster_name, worker_node_type, cluster_source, tags
  FROM {{ s.clusters }}
  WHERE array_contains(split(:workspaces, ','), workspace_id)
  QUALIFY row_number() OVER (PARTITION BY workspace_id, cluster_id ORDER BY change_time DESC) = 1
),
cc AS (
  SELECT workspace_id, usage_metadata.cluster_id AS cluster_id, sum(custo_lista_usd) AS custo_usd
  FROM custo WHERE usage_metadata.cluster_id IS NOT NULL GROUP BY ALL
)
SELECT c.workspace_id, c.cluster_id, l.cluster_name, l.worker_node_type, l.cluster_source, l.tags,
       round(c.cpu_media, 1) AS cpu_media, round(c.cpu_p95, 1) AS cpu_p95, round(c.mem_media, 1) AS mem_media, round(c.mem_p95, 1) AS mem_p95,
       c.amostras, c.dias, round(cc.custo_usd, 2) AS custo_usd
FROM cpu c
JOIN cl l ON l.workspace_id = c.workspace_id AND l.cluster_id = c.cluster_id
LEFT JOIN cc ON cc.workspace_id = c.workspace_id AND cc.cluster_id = c.cluster_id
LEFT ANTI JOIN streaming st ON st.workspace_id = c.workspace_id AND st.cluster_id = c.cluster_id
WHERE c.amostras >= :amostras_min AND c.cpu_p95 < :cpu_p95_max
