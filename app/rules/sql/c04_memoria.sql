-- C04 (opcional): swap médio dos workers (o driver só quando o cluster não tem workers). CPU baixa com swap não é
-- folga: reduzir nós derrubaria o job. Sem a coluna na fonte, o C04 segue só com o bloqueio pela memória p95.
SELECT workspace_id, cluster_id,
       coalesce(avg(mem_swap_percent) FILTER (WHERE NOT driver), avg(mem_swap_percent)) AS swap_media
FROM {{ s.node_timeline }}
WHERE start_time >= date_sub(current_date(), :dias)
  AND array_contains(split(:workspaces, ','), workspace_id)
GROUP BY ALL
