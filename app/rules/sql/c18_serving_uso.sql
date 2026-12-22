-- C18/C40: demanda de cada endpoint de serving pelo log de requisições. endpoint_usage só registra
-- endpoints com usage tracking ligado: requisições nos 90 dias servem de prova de que o log está ligado;
-- sem nenhuma, "zero requisições" não prova falta de demanda. Opcional (fonte pode faltar na conta).
WITH se AS (
  SELECT workspace_id, endpoint_id, served_entity_id
  FROM {{ s.served_entities }}
  WHERE array_contains(split(:workspaces, ','), workspace_id)
  QUALIFY row_number() OVER (PARTITION BY served_entity_id ORDER BY change_time DESC) = 1
)
SELECT s.workspace_id, s.endpoint_id,
       count_if(u.request_time >= date_sub(current_date(), :dias)) AS requisicoes,
       count(*) AS requisicoes_90d,
       count(DISTINCT CASE WHEN u.request_time >= date_sub(current_date(), :dias) THEN date_trunc('HOUR', u.request_time) END) AS horas_com_demanda,
       max(u.request_time) AS ultima_requisicao
FROM {{ s.endpoint_usage }} u JOIN se s ON s.served_entity_id = u.served_entity_id
WHERE u.request_time >= date_sub(current_date(), 90)
GROUP BY ALL
