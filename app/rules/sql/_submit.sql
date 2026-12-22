submit AS (
  -- Execuções disparadas de fora do Databricks (SUBMIT_RUN: Airflow/Composer, ADF...): cada disparo ganha um job_id
  -- próprio, então o mesmo passo do DAG apareceria como milhares de "jobs" de uma execução só. O job_id vira o DAG
  -- pelo run_name sem os sufixos de data (orquestrador_externo.regex_run_name), por workspace. Sem run_name, fica o
  -- job_id. dag_id = "<workspace>:<run_name normalizado>".
  SELECT workspace_id, job_id, dag, concat(workspace_id, ':', dag) AS dag_id
  FROM (
    SELECT workspace_id, job_id,
           max_by(nullif(regexp_replace(run_name, :regex_run_name, ''), ''), period_start_time) AS dag
    FROM {{ s.job_run_timeline }}
    WHERE period_start_time >= date_sub(current_date(), :dias) AND run_type = 'SUBMIT_RUN' AND run_name IS NOT NULL
    GROUP BY ALL
  )
  WHERE dag IS NOT NULL
)
