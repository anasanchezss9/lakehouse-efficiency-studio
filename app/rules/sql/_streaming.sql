streaming AS (
  -- Clusters com sinal de streaming: tarefas de job sobrepostas (mais horas de tarefa do que horas ligado) ou uma
  -- tarefa de 12 h ou mais. Streams costumam rodar como tarefas longas de job num all-purpose, e aí o C32 não os
  -- marca. Esses clusters ficam fora do C03 (auto-termination não desliga cluster com stream rodando), do C04
  -- (CPU baixa não diz nada da memória do estado do stream) e do C43 (preempção derruba o stream).
  SELECT t.workspace_id, t.cluster_id
  FROM (
    SELECT workspace_id, cluster_id, sum(seg) / 3600 AS horas_tarefa, max(seg) / 3600 AS tarefa_max_h
    FROM (
      SELECT workspace_id, run_id, cid AS cluster_id, sum(timestampdiff(SECOND, period_start_time, period_end_time)) AS seg
      FROM {{ s.job_task_run_timeline }}
      LATERAL VIEW explode(compute_ids) c AS cid
      WHERE period_start_time >= date_sub(current_date(), :dias)
        AND array_contains(split(:workspaces, ','), workspace_id)
      GROUP BY ALL
    )
    GROUP BY ALL
  ) t
  LEFT JOIN (
    SELECT workspace_id, cluster_id, sum(timestampdiff(SECOND, start_time, end_time)) / 3600 AS horas_ligado
    FROM {{ s.node_timeline }}
    WHERE driver AND start_time >= date_sub(current_date(), :dias)
      AND array_contains(split(:workspaces, ','), workspace_id)
    GROUP BY ALL
  ) l ON l.workspace_id = t.workspace_id AND l.cluster_id = t.cluster_id
  WHERE t.tarefa_max_h >= 12 OR (l.horas_ligado > 0 AND t.horas_tarefa > l.horas_ligado)
)
