-- C03: all-purpose sem auto-termination ou com valor alto. O limite por workspace
-- (dev/sandbox x demais) é aplicado no Python; aqui filtra pelo menor deles. Clusters com sinal de streaming
-- ficam de fora: o auto-termination não desliga cluster com stream rodando (_streaming.sql).
WITH {{ custo }}, {{ streaming }},
ap AS (
  SELECT workspace_id, cluster_id, cluster_name, owned_by, auto_termination_minutes,
         worker_node_type, dbr_version, cluster_source, tags, delete_time
  FROM {{ s.clusters }}
  WHERE cluster_source IN ('UI', 'API')
    AND array_contains(split(:workspaces, ','), workspace_id)
  QUALIFY row_number() OVER (PARTITION BY workspace_id, cluster_id ORDER BY change_time DESC) = 1
),
nt AS (
  SELECT n.workspace_id, n.cluster_id, n.start_time, n.end_time,
         n.cpu_user_percent + n.cpu_system_percent < :cpu_ociosa AS ocioso,
         coalesce(timestampdiff(MINUTE, lag(n.end_time) OVER (PARTITION BY n.workspace_id, n.cluster_id ORDER BY n.start_time),
                                n.start_time), 999) AS gap_min
  FROM {{ s.node_timeline }} n
  LEFT SEMI JOIN ap ON ap.workspace_id = n.workspace_id AND ap.cluster_id = n.cluster_id
  WHERE n.driver
    AND n.start_time >= date_sub(current_date(), :dias)
    AND array_contains(split(:workspaces, ','), n.workspace_id)
),
-- Trechos contínuos de ociosidade (CPU baixa, sem o cluster ter desligado no meio). O auto-termination só desliga
-- depois do limite: o que ele poupa é o que passa do limite em cada trecho, não toda hora ociosa.
trechos AS (
  SELECT workspace_id, cluster_id, grupo, sum(timestampdiff(SECOND, start_time, end_time)) / 60 AS minutos
  FROM (SELECT *, sum(CASE WHEN ocioso AND gap_min <= 2 THEN 0 ELSE 1 END)
                    OVER (PARTITION BY workspace_id, cluster_id ORDER BY start_time) AS grupo
        FROM nt)
  WHERE ocioso
  GROUP BY ALL
),
ociosos AS (
  SELECT workspace_id, cluster_id,
         sum(greatest(minutos - :limite_dev, 0)) / 60     AS horas_alem_limite_dev,
         sum(greatest(minutos - :limite_padrao, 0)) / 60  AS horas_alem_limite_padrao
  FROM trechos GROUP BY ALL
),
horas AS (
  SELECT workspace_id, cluster_id,
         sum(timestampdiff(SECOND, start_time, end_time)) / 3600 AS horas_ligado,
         coalesce(sum(CASE WHEN ocioso THEN timestampdiff(SECOND, start_time, end_time) END), 0) / 3600 AS horas_ociosas,
         count(DISTINCT date(start_time)) AS dias_observados
  FROM nt
  GROUP BY ALL
),
cc AS (
  SELECT workspace_id, usage_metadata.cluster_id AS cluster_id, sum(custo_lista_usd) AS custo_usd
  FROM custo
  WHERE usage_metadata.cluster_id IS NOT NULL
  GROUP BY ALL
)
SELECT ap.workspace_id, ap.cluster_id, ap.cluster_name, ap.owned_by, ap.auto_termination_minutes,
       ap.worker_node_type, ap.dbr_version, ap.tags,
       round(h.horas_ligado, 1)  AS horas_ligado,
       round(h.horas_ociosas, 1) AS horas_ociosas,
       round(o.horas_alem_limite_dev, 2) AS horas_alem_limite_dev, round(o.horas_alem_limite_padrao, 2) AS horas_alem_limite_padrao,
       h.dias_observados,
       round(cc.custo_usd, 2)    AS custo_usd
FROM ap
LEFT JOIN horas h ON h.workspace_id = ap.workspace_id AND h.cluster_id = ap.cluster_id
LEFT JOIN ociosos o ON o.workspace_id = ap.workspace_id AND o.cluster_id = ap.cluster_id
LEFT JOIN cc      ON cc.workspace_id = ap.workspace_id AND cc.cluster_id = ap.cluster_id
LEFT ANTI JOIN streaming st ON st.workspace_id = ap.workspace_id AND st.cluster_id = ap.cluster_id
WHERE ap.delete_time IS NULL
  AND (ap.auto_termination_minutes IS NULL OR ap.auto_termination_minutes = 0
       OR ap.auto_termination_minutes > :limite_minimo)
