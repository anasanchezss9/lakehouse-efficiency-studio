-- C13: carga só SQL em cluster all-purpose, candidata a SQL Warehouse serverless.
-- Fonte: comandos de notebook no audit (notebook.runCommand, exige audit verboso), com a linguagem,
-- o cluster e o tempo de execução. Horas ativas de SQL = janelas de 10 min com algum comando SQL.
WITH {{ custo }},
ap AS (
  SELECT workspace_id, cluster_id, cluster_name, owned_by, policy_id, worker_node_type, driver_node_type,
         coalesce(min_autoscale_workers, worker_count, 0) AS workers_min, tags
  FROM {{ s.clusters }}
  WHERE cluster_source IN ('UI', 'API') AND array_contains(split(:workspaces, ','), workspace_id)
  QUALIFY row_number() OVER (PARTITION BY workspace_id, cluster_id ORDER BY change_time DESC) = 1
),
cmd AS (
  SELECT workspace_id, request_params['clusterId'] AS cluster_id, request_params['notebookId'] AS notebook_id,
         user_identity.email AS usuario, lower(request_params['commandLanguage']) AS linguagem,
         try_cast(request_params['executionTime'] AS DOUBLE) AS seg, event_time
  FROM {{ s.audit }}
  WHERE service_name = 'notebook' AND action_name = 'runCommand'
    AND event_date >= date_sub(current_date(), :dias)
    AND array_contains(split(:workspaces, ','), workspace_id)
),
por_cluster AS (
  SELECT workspace_id, cluster_id,
         count(*)                                                                AS comandos,
         count(DISTINCT usuario)                                                 AS usuarios,
         count(DISTINCT CASE WHEN linguagem = 'sql' THEN usuario END)            AS usuarios_sql,
         sum(seg) / 3600                                                         AS horas_exec,
         sum(CASE WHEN linguagem = 'sql' THEN seg END) / 3600                    AS horas_exec_sql,
         count(DISTINCT CASE WHEN linguagem = 'sql'
                             THEN date_trunc('HOUR', event_time) || ':' || floor(minute(event_time) / 10) END) / 6.0
                                                                                 AS horas_ativas_sql
  FROM cmd GROUP BY ALL
),
por_usuario AS (    -- usuários que só usam SQL no cluster: o grupo que dá para mover primeiro
  SELECT workspace_id, cluster_id, collect_set(usuario) AS so_sql
  FROM (SELECT workspace_id, cluster_id, usuario FROM cmd GROUP BY ALL HAVING min(linguagem) = 'sql' AND max(linguagem) = 'sql')
  GROUP BY ALL
),
ligado AS (
  SELECT workspace_id, cluster_id, sum(timestampdiff(SECOND, start_time, end_time)) / 3600 AS horas_ligado
  FROM {{ s.node_timeline }}
  WHERE driver AND start_time >= date_sub(current_date(), :dias) AND array_contains(split(:workspaces, ','), workspace_id)
  GROUP BY ALL
),
custo_cluster AS (
  SELECT workspace_id, usage_metadata.cluster_id AS cluster_id, sum(custo_lista_usd) AS custo_usd
  FROM custo WHERE sku_name ILIKE '%ALL_PURPOSE%' GROUP BY ALL
)
SELECT a.workspace_id, a.cluster_id, a.cluster_name, a.owned_by, a.policy_id, a.worker_node_type, a.driver_node_type,
       a.workers_min, a.tags,
       p.comandos, p.usuarios, p.usuarios_sql, coalesce(size(u.so_sql), 0) AS usuarios_so_sql, slice(u.so_sql, 1, 10) AS exemplos_so_sql,
       round(p.horas_exec, 1) AS horas_exec, round(p.horas_exec_sql, 1) AS horas_exec_sql,
       round(p.horas_exec_sql / nullif(p.horas_exec, 0), 2) AS fracao_sql,
       round(p.horas_ativas_sql, 1) AS horas_ativas_sql,
       round(l.horas_ligado, 1) AS horas_ligado,
       round(c.custo_usd, 2) AS custo_dbu_usd
FROM por_cluster p
JOIN ap a ON a.workspace_id = p.workspace_id AND a.cluster_id = p.cluster_id
LEFT JOIN por_usuario u ON u.workspace_id = p.workspace_id AND u.cluster_id = p.cluster_id
LEFT JOIN ligado l ON l.workspace_id = p.workspace_id AND l.cluster_id = p.cluster_id
LEFT JOIN custo_cluster c ON c.workspace_id = p.workspace_id AND c.cluster_id = p.cluster_id
WHERE p.comandos >= :comandos_min
  AND (p.horas_exec_sql / nullif(p.horas_exec, 0) >= :fracao_sql_min OR coalesce(size(u.so_sql), 0) >= :usuarios_so_sql_min)
ORDER BY custo_dbu_usd DESC NULLS LAST
