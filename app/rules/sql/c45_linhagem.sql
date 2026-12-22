-- C45: tempestividade consumida. Arestas da linhagem para o grafo produtor -> tabela -> consumidor:
-- escritas de jobs e pipelines nos workspaces da análise e leituras dessas tabelas em QUALQUER
-- workspace (o consumidor pode estar em outro). Eventos a menos de :sessao_min minutos um do outro,
-- do mesmo consumidor na mesma tabela, contam como uma leitura só (uma atualização de dashboard
-- dispara várias consultas; uma execução escreve em vários passos). Leituras indiretas (por view)
-- contam: a view fica tão atual quanto a tabela de baixo. Execuções disparadas de fora (SUBMIT_RUN, orquestrador
-- externo) ganham um job_id por disparo: viram um produtor/leitor só por DAG (submit, abaixo), com cadência e leitores.
{% from "_internas.sql" import nao_interna %}
WITH {{ submit }},
lin AS (
  SELECT l.workspace_id, l.source_table_full_name AS fonte, l.target_table_full_name AS alvo, l.event_time, l.created_by,
         CASE WHEN l.entity_metadata.dlt_pipeline_info.dlt_pipeline_id IS NOT NULL THEN 'PIPELINE'
              WHEN d.dag IS NOT NULL                                             THEN 'DAG'
              WHEN l.entity_metadata.job_info.job_id IS NOT NULL                 THEN 'JOB'
              WHEN l.entity_metadata.genie_space_id IS NOT NULL                  THEN 'GENIE'
              WHEN coalesce(l.entity_metadata.dashboard_id, l.entity_metadata.legacy_dashboard_id) IS NOT NULL THEN 'DASHBOARD'
              WHEN l.entity_metadata.alert_id IS NOT NULL                        THEN 'ALERTA'
              WHEN l.entity_metadata.app_id IS NOT NULL                          THEN 'APP'
              WHEN l.entity_metadata.sql_query_id IS NOT NULL                    THEN 'QUERY'
              WHEN l.entity_metadata.notebook_id IS NOT NULL                     THEN 'NOTEBOOK'
              ELSE 'USUARIO' END                                                 AS ent_tipo,
         coalesce(l.entity_metadata.dlt_pipeline_info.dlt_pipeline_id, d.dag_id, l.entity_metadata.job_info.job_id,
                  l.entity_metadata.genie_space_id, l.entity_metadata.dashboard_id, l.entity_metadata.legacy_dashboard_id,
                  l.entity_metadata.alert_id, l.entity_metadata.app_id, l.entity_metadata.sql_query_id,
                  l.entity_metadata.notebook_id, l.created_by, 'desconhecido')     AS ent_id
  FROM {{ s.table_lineage }} l
  LEFT JOIN submit d ON d.workspace_id = l.workspace_id AND d.job_id = l.entity_metadata.job_info.job_id
  WHERE l.event_date >= date_sub(current_date(), :dias)
),
escritas AS (
  SELECT workspace_id, ent_tipo, ent_id, alvo AS tabela, date_trunc('MINUTE', event_time) AS m, CAST(NULL AS STRING) AS usuario
  FROM lin
  WHERE alvo IS NOT NULL AND ent_tipo IN ('JOB', 'PIPELINE', 'DAG') AND coalesce(fonte, '') <> alvo
    AND array_contains(split(:workspaces, ','), workspace_id) AND {{ nao_interna('alvo') }}
),
tabelas AS (SELECT DISTINCT tabela FROM escritas),
leituras AS (
  SELECT l.workspace_id, l.ent_tipo, l.ent_id, l.fonte AS tabela, date_trunc('MINUTE', l.event_time) AS m, l.created_by AS usuario
  FROM lin l LEFT SEMI JOIN tabelas t ON t.tabela = l.fonte
  WHERE coalesce(l.alvo, '') <> l.fonte
),
distintos AS (
  SELECT evento, ent_tipo, ent_id, tabela, m, max(workspace_id) AS workspace_id
  FROM (SELECT 'escrita' AS evento, * FROM escritas UNION ALL SELECT 'leitura', * FROM leituras)
  GROUP BY ALL
),
marcados AS (
  SELECT *, coalesce(timestampdiff(MINUTE, lag(m) OVER w, m), 1000000) >= :sessao_min AS nova
  FROM distintos
  WINDOW w AS (PARTITION BY evento, ent_tipo, ent_id, tabela ORDER BY m)
),
sessoes AS (
  SELECT evento, ent_tipo, ent_id, tabela, workspace_id, m,
         timestampdiff(MINUTE, lag(m) OVER w, m)  AS gap,
         row_number() OVER (PARTITION BY evento, ent_tipo, ent_id, tabela ORDER BY m DESC) AS rn
  FROM marcados
  WHERE nova
  WINDOW w AS (PARTITION BY evento, ent_tipo, ent_id, tabela ORDER BY m)
),
horas AS (
  SELECT evento, ent_tipo, ent_id, tabela, map_from_entries(collect_list(struct(h, n))) AS horas
  FROM (SELECT evento, ent_tipo, ent_id, tabela, hour(from_utc_timestamp(m, :fuso)) AS h, count(*) AS n
        FROM sessoes WHERE evento = 'leitura' GROUP BY ALL)
  GROUP BY ALL
),
usuarios AS (
  SELECT ent_tipo, ent_id, tabela, count(DISTINCT usuario) AS usuarios, slice(collect_set(usuario), 1, 5) AS exemplos_usuarios
  FROM leituras GROUP BY ALL
),
agg AS (
  SELECT evento, ent_tipo, ent_id, tabela, max(workspace_id)            AS workspace_id,
         count(*)                                                       AS sessoes,
         count(DISTINCT date(m))                                        AS dias,
         percentile_approx(gap, 0.5)                                    AS p50_min,
         percentile_approx(gap, 0.9)                                    AS p90_min,
         min(m)                                                         AS primeira,
         max(m)                                                         AS ultima,
         array_sort(collect_list(CASE WHEN rn <= 5 THEN m END))         AS ultimas
  FROM sessoes
  GROUP BY ALL
),
-- Corte justo no limite de arestas: cada tabela leva primeiro o escritor e o leitor mais frequentes (rk = 1), depois
-- o segundo de cada uma, e assim por diante. Ordenar só por evento deixava todas as escritas antes das leituras, e
-- no limite as tabelas ficavam "sem consumidor". arestas_tabela diz quantas a tabela tinha (para marcar o corte).
ranqueado AS (
  SELECT *, row_number() OVER (PARTITION BY evento, tabela ORDER BY sessoes DESC, ent_tipo, ent_id) AS rk,
         count(*) OVER (PARTITION BY evento, tabela) AS arestas_tabela
  FROM agg
)
SELECT a.evento, a.ent_tipo, a.ent_id, a.tabela, a.workspace_id, a.sessoes, a.dias, a.p50_min, a.p90_min,
       a.primeira, a.ultima, a.ultimas, h.horas, u.usuarios, u.exemplos_usuarios, a.arestas_tabela
FROM ranqueado a
LEFT JOIN horas h    ON h.evento = a.evento AND h.ent_tipo = a.ent_tipo AND h.ent_id = a.ent_id AND h.tabela = a.tabela
LEFT JOIN usuarios u ON a.evento = 'leitura' AND u.ent_tipo = a.ent_tipo AND u.ent_id = a.ent_id AND u.tabela = a.tabela
ORDER BY a.rk, a.sessoes DESC, a.evento
LIMIT :max_arestas
