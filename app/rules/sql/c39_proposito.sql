-- C39: perfil de cada workspace para sugerir o propósito (produção, desenvolvimento, sandbox, BI, IA/Apps,
-- misto): mix de gasto por produto, execuções agendadas × manuais e pessoas com gasto próprio. O Python
-- classifica com o nome e os limiares; o admin confirma ou troca na tela Admin.
WITH {{ custo }},
p AS (
  SELECT workspace_id,
         sum(custo_lista_usd) AS total,
         sum(CASE WHEN billing_origin_product IN ('JOBS', 'DLT', 'LAKEFLOW_CONNECT') THEN custo_lista_usd ELSE 0 END) AS lote,
         sum(CASE WHEN billing_origin_product IN ('ALL_PURPOSE', 'INTERACTIVE') THEN custo_lista_usd ELSE 0 END) AS interativo,
         sum(CASE WHEN billing_origin_product IN ('SQL', 'GENIE') THEN custo_lista_usd ELSE 0 END) AS bi,
         sum(CASE WHEN billing_origin_product IN ('MODEL_SERVING', 'VECTOR_SEARCH', 'AI_FUNCTIONS', 'AGENT_BRICKS', 'APPS', 'AI_GATEWAY',
                                                  'AI_RUNTIME', 'LAKEBASE', 'SUPERVISOR_AGENT', 'AGENT_EVALUATION', 'FEATURE_STORE')
                  THEN custo_lista_usd ELSE 0 END) AS apps_ia,
         count(DISTINCT CASE WHEN identity_metadata.run_as LIKE '%@%' THEN identity_metadata.run_as END) AS usuarios
  FROM custo GROUP BY ALL
),
r AS (
  SELECT workspace_id,
         count_if(trigger_type IN ('CRON', 'PERIODIC', 'FILE_ARRIVAL', 'TABLE', 'CONTINUOUS')) AS execucoes_agendadas,
         count(*) AS execucoes
  FROM {{ s.job_run_timeline }}
  WHERE period_start_time >= date_sub(current_date(), :dias) AND array_contains(split(:workspaces, ','), workspace_id)
  GROUP BY ALL
),
w AS (SELECT workspace_id, workspace_name FROM {{ s.workspaces_latest }})
SELECT p.workspace_id, w.workspace_name, round(p.total, 2) AS custo_usd,
       round(lote / total, 3) AS frac_lote, round(interativo / total, 3) AS frac_interativo,
       round(bi / total, 3) AS frac_bi, round(apps_ia / total, 3) AS frac_apps_ia, p.usuarios,
       coalesce(r.execucoes_agendadas, 0) AS execucoes_agendadas, coalesce(r.execucoes, 0) AS execucoes
FROM p LEFT JOIN w ON w.workspace_id = p.workspace_id
LEFT JOIN r ON r.workspace_id = p.workspace_id
WHERE p.total > 0
ORDER BY custo_usd DESC
