-- C21: pools com instâncias ociosas mantidas por min_idle_instances. O custo é de VM da nuvem.
WITH pools AS (
  SELECT workspace_id, instance_pool_id, instance_pool_name, node_type, min_idle_instances,
         idle_instance_autotermination_minutes, max_capacity
  FROM {{ s.instance_pools }}
  WHERE array_contains(split(:workspaces, ','), workspace_id)
  QUALIFY row_number() OVER (PARTITION BY workspace_id, instance_pool_id ORDER BY change_time DESC) = 1 AND delete_time IS NULL
),
cl AS (
  SELECT workspace_id, cluster_id, worker_instance_pool_id FROM {{ s.clusters }}
  WHERE worker_instance_pool_id IS NOT NULL
  QUALIFY row_number() OVER (PARTITION BY workspace_id, cluster_id ORDER BY change_time DESC) = 1
),
uso AS (
  SELECT c.workspace_id, c.worker_instance_pool_id AS instance_pool_id,
         sum(timestampdiff(SECOND, n.start_time, n.end_time)) / 3600 AS horas_no_em_uso,
         count(DISTINCT date(n.start_time)) AS dias_com_uso
  FROM {{ s.node_timeline }} n JOIN cl c ON c.workspace_id = n.workspace_id AND c.cluster_id = n.cluster_id
  WHERE n.start_time >= date_sub(current_date(), :dias)
  GROUP BY ALL
)
SELECT p.*, coalesce(u.horas_no_em_uso, 0) AS horas_no_em_uso, coalesce(u.dias_com_uso, 0) AS dias_com_uso
FROM pools p LEFT JOIN uso u ON u.workspace_id = p.workspace_id AND u.instance_pool_id = p.instance_pool_id
WHERE p.min_idle_instances > 0
