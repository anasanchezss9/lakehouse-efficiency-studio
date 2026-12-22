-- C09, passo 2: nome de cada catálogo com custo de Data Classification. A resposta do getCatalog no audit traz o id;
-- o catálogo classificado é lido todo dia, então uma janela curta (:dias_nomes) basta. Só os :catalog_ids do passo 1.
SELECT get_json_object(response.result, '$.id') AS catalog_id, max(request_params['name_arg']) AS catalogo
FROM {{ s.audit }}
WHERE service_name = 'unityCatalog' AND action_name = 'getCatalog' AND event_date >= date_sub(current_date(), :dias_nomes)
  AND response.result IS NOT NULL
  AND array_contains(split(:catalog_ids, ','), get_json_object(response.result, '$.id'))
GROUP BY 1
