-- C14: jobs com sucesso abaixo do limiar (nível 2) e com 100% de falha ainda agendados
-- (nível 1, candidato à ação "pausar"). Só a linha final da execução tem result_state.
-- Regra alternativa da instalação: N falhas seguidas desde o último sucesso (:falhas_consecutivas,
-- 0 desliga). Jobs já pausados entram para separar as pausas do processo do próprio cliente.
-- Falha é só FAILED, ERROR e TIMED_OUT, como no C15. Cancelada (inclusive o reinício manual de um job contínuo),
-- pulada (SKIPPED) e bloqueada (BLOCKED) ficam fora da conta: nem sucesso, nem falha.
WITH {{ custo }},
fim AS (
  SELECT workspace_id, job_id, run_id, result_state, termination_code, period_end_time
  FROM {{ s.job_run_timeline }}
  WHERE period_start_time >= date_sub(current_date(), :dias)
    AND result_state IS NOT NULL
    AND run_type = 'JOB_RUN'
    AND array_contains(split(:workspaces, ','), workspace_id)
    AND upper(result_state) IN ('SUCCEEDED', 'FAILED', 'ERROR', 'TIMED_OUT')
),
-- Execução em andamento: tem linhas recentes na timeline e nenhuma linha final (sem result_state). Sem isso o
-- "último resultado" seria o da última execução terminada, mesmo com o job rodando agora (ex.: streaming contínuo).
rodando AS (
  SELECT workspace_id, job_id, max(ate) AS rodando_ate, max_by(run_id, ate) AS run_em_andamento
  FROM (
    SELECT workspace_id, job_id, run_id, max(period_end_time) AS ate
    FROM {{ s.job_run_timeline }}
    WHERE period_start_time >= date_sub(current_date(), 2)
      AND run_type = 'JOB_RUN'
      AND array_contains(split(:workspaces, ','), workspace_id)
    GROUP BY ALL
    HAVING count_if(result_state IS NOT NULL) = 0
  )
  GROUP BY ALL
),
ultimo_ok AS (
  SELECT workspace_id, job_id, max(CASE WHEN result_state = 'SUCCEEDED' THEN period_end_time END) AS ultimo_sucesso
  FROM fim GROUP BY ALL
),
jobs_atual AS (
  SELECT workspace_id, job_id, name, trigger_type, paused, tags, deployment.kind AS deployment_kind,
         creator_user_name, run_as_user_name, delete_time
  FROM {{ s.jobs }}
  WHERE array_contains(split(:workspaces, ','), workspace_id)
  QUALIFY row_number() OVER (PARTITION BY workspace_id, job_id ORDER BY change_time DESC) = 1
),
custo_job AS (
  SELECT workspace_id, usage_metadata.job_id AS job_id, sum(custo_lista_usd) AS custo_usd
  FROM custo
  WHERE usage_metadata.job_id IS NOT NULL
  GROUP BY ALL
)
SELECT f.workspace_id, f.job_id,
       first(j.name) AS name, first(j.trigger_type) AS trigger_type, first(j.paused) AS paused,
       first(j.tags) AS tags, first(j.deployment_kind) AS deployment_kind,
       first(j.creator_user_name) AS creator_user_name, first(j.run_as_user_name) AS run_as_user_name,
       count(*)                                                         AS execucoes,
       count_if(f.result_state = 'SUCCEEDED')                           AS sucessos,
       round(100 * count_if(f.result_state = 'SUCCEEDED') / count(*), 0) AS pct_sucesso,
       max_by(f.result_state, f.period_end_time)                        AS ultimo_resultado,
       max_by(f.termination_code, f.period_end_time)                    AS ultimo_codigo,
       max(f.period_end_time)                                           AS ultima_execucao,
       count(DISTINCT date(f.period_end_time))                          AS dias_com_execucao,
       count_if(f.result_state <> 'SUCCEEDED'
                AND (u.ultimo_sucesso IS NULL OR f.period_end_time > u.ultimo_sucesso)) AS falhas_seguidas,
       u.ultimo_sucesso                                                 AS ultimo_sucesso,
       round(first(c.custo_usd), 2)                                     AS custo_usd,
       first(r.rodando_ate)                                             AS rodando_ate,
       first(r.run_em_andamento)                                        AS run_em_andamento
FROM fim f
JOIN jobs_atual j ON j.workspace_id = f.workspace_id AND j.job_id = f.job_id
LEFT JOIN custo_job c ON c.workspace_id = f.workspace_id AND c.job_id = f.job_id
LEFT JOIN ultimo_ok u ON u.workspace_id = f.workspace_id AND u.job_id = f.job_id
LEFT JOIN rodando r ON r.workspace_id = f.workspace_id AND r.job_id = f.job_id
WHERE j.delete_time IS NULL
GROUP BY f.workspace_id, f.job_id, u.ultimo_sucesso
HAVING pct_sucesso < :pct_sucesso_max OR (:falhas_consecutivas > 0 AND falhas_seguidas >= :falhas_consecutivas)
ORDER BY pct_sucesso, execucoes DESC
