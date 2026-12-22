-- C09, passo 3 (por lote de workspaces): tabelas criadas e excluídas nos catálogos com custo de Data Classification,
-- separando nomes com data ("safras": cada dia um nome novo, que a classificação trata como tabela nova). Eventos do
-- Unity Catalog chegam no audit com workspace_id = '0' (nível de conta): o workspace de origem fica em
-- request_params['workspace_id'].
-- Recorte (o audit é a maior system table da conta): só createTable/deleteTable, só os workspaces do lote (os que têm
-- custo), só os catálogos com custo (:catalogos, nomes do passo 2) e só os últimos :dias_criacoes dias (as razões
-- safras ÷ nomes e criações ÷ nome não dependem do tamanho da janela).
WITH uc AS (
  SELECT coalesce(nullif(workspace_id, '0'), request_params['workspace_id']) AS ws,
         coalesce(request_params['catalog_name'], split(request_params['full_name_arg'], '[.]')[0]) AS catalogo,
         action_name, request_params
  FROM {{ s.audit }}
  WHERE service_name = 'unityCatalog' AND event_date >= date_sub(current_date(), :dias_criacoes)
    AND action_name IN ('createTable', 'deleteTable')
    AND array_contains(split(:workspaces, ','), coalesce(nullif(workspace_id, '0'), request_params['workspace_id']))
)
SELECT ws AS workspace_id, catalogo,
       count_if(action_name = 'createTable')                                                     AS criacoes,
       count(DISTINCT CASE WHEN action_name = 'createTable'
                           THEN request_params['schema_name'] || '.' || request_params['name'] END) AS nomes_distintos,
       count(DISTINCT CASE WHEN action_name = 'createTable' AND request_params['name'] RLIKE :regex_safra
                           THEN request_params['schema_name'] || '.' || request_params['name'] END) AS nomes_safra,
       count_if(action_name = 'deleteTable')                                                     AS exclusoes,
       slice(collect_set(CASE WHEN action_name = 'createTable' AND request_params['name'] RLIKE :regex_safra
                              THEN request_params['schema_name'] END), 1, 10)                   AS schemas_safra
FROM uc
WHERE array_contains(split(:catalogos, ','), catalogo)
GROUP BY ALL
