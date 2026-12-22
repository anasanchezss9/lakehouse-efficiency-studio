-- C40: pools que mantêm instâncias ociosas (min_idle_instances > 0) e por isso nunca chegam a zero.
-- A economia dessas horas de VM é do C21 (mesmo custo): aqui o pool só entra no inventário do C40.
SELECT workspace_id, instance_pool_id, instance_pool_name, node_type, min_idle_instances, idle_instance_autotermination_minutes
FROM {{ s.instance_pools }}
WHERE array_contains(split(:workspaces, ','), workspace_id) AND :dias > 0
QUALIFY row_number() OVER (PARTITION BY workspace_id, instance_pool_id ORDER BY change_time DESC) = 1
  AND delete_time IS NULL AND min_idle_instances > 0
