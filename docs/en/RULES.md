# Lakehouse Efficiency Studio rules (checks)

This document describes each check implemented in `app/rules`: what it detects, where it reads from,
the thresholds, how it estimates savings (with the assumptions), confidence, the available fix and how
it takes part in the savings cascade.

Related documents: [Installation](INSTALLATION.md), [Operations](OPERATIONS.md) and [Security](SECURITY.md).

## 1. How the rules work

- **SQL finds, Python decides and prices.** Each check has one or more files in `app/rules/sql/`. The
  SQL reads only the source layer views (`<catalog>.<schema_fontes>.<name>`, which in production are
  `SELECT *` over `system.*`), and Python applies thresholds, computes savings and builds the finding.
- **Shared cost base** (`_custo.sql`): `billing_usage` joined to `list_prices` on SKU, cloud, unit and
  USD currency, using the price in effect at the end of each usage record. List cost =
  `usage_quantity × pricing.effective_list.default`, filtered by period and workspaces.
- **Monthly value:** `USD cost for the period × 30 ÷ days × (1 − discount) × exchange rate`.
- **Real prices, when the account has them** (`precos_conta.sql`, `vm_cluster.sql`): the effective
  contract discount (`system.billing.account_prices` against list price over the period's usage, on the
  covered SKUs) replaces the `desconto` parameter, and the VM cost per cluster
  (`system.billing.cloud_infra_cost`, in preview, AWS only today) replaces the `preco_vm × hours ×
  nodes` estimate. Without the tables or rows, the parameters stay. The Overview shows which was used
  (the "Contract prices and VM cost" line).
- **Jobs ÷ All-purpose ratio:** lowest per-DBU price of Premium classic Jobs divided by the lowest
  Premium classic All-purpose price without Photon, both from current `list_prices`. Without prices,
  0.3 is used.
- **Severity** (where the rule uses the cost scale): monthly savings of USD 1000 or more is high, 200 or
  more is medium, below that is low.
- **Confidence:** high when the measurement covers the fact directly; medium when there is allocation
  or a short sample; low when savings depend on an assumption or a live estimate.
- **Priority:** monthly savings divided by the effort weight (trivial 1, low 2, medium 4, high 8).
- **Access failures:** if a source is missing or not readable, the check shows "no access" and the
  others continue.
- **Thresholds:** in `app/rules/thresholds.yaml`. Numeric ones can be adjusted on the Admin tab
  (`limiares.<check>.<key>`). `geral.amostra_minima_dias` (7) sets the minimum sample used for C02
  confidence.

## 2. Savings cascade

Findings on the same cost do not add up. The cascade (`app/rules/cascata.py`) computes the net savings
shown in the Overview:

1. Only open findings with savings above zero are considered.
2. Findings are grouped by the object that carries the cost (`custo_ref`, e.g. `cluster:<id>`,
   `job:<id>`, `warehouse:<id>`, `tabela:<name>`).
3. **Same lever, same object:** only the largest finding is kept. C06, C07, C22 and C45 are the same
   lever ("frequency"); so are C32 and C02 ("job compute": moving all-purpose to job compute) and C18 and C40
   ("scale to zero": shutting down the same idle endpoint); every other check is its own lever.
4. The group base is the largest monthly base cost among the group's findings.
5. Levers are applied in `ORDEM` order:

   `C32 → C02 → C61 → C13 → C03 → C21 → C18 → C40 → C04 → C43 → C34 → C41 → C44 → C05 → C08 → C06 → C45 → C07 → C22 →
   C16 → C09 → C24 → C46 → C01`

   Shutting down comes before resizing (C18/C40 before C44 and C05 on the same warehouse or endpoint).
   Checks not in the list (C10, C12, C14, C15, C19, C25, C33, C35, C36, C38, C39, C42) go last; none of
   them has savings (C33 and C42 show cost at risk; C35, three comparison columns; C39 is configuration).
6. For each lever, if the group has a base: the finding's reduction fraction (savings ÷ the finding's
   own base cost) is applied to what is left; the value is capped at what is left; what is left
   decreases. Without a known base, the finding's savings are counted as is.
7. **Already-net checks:** C06, C07, C08, C22 and C45 already deduct the C02 migration in their own
   calculation. For them the cascade does not re-apply the fraction; it only caps at what is left and
   avoids counting the same lever twice.
8. **Never above gross:** when bases differ on the same object (C13 counts DBU + VM, C04 only DBU), a
   finding's net value is capped at its own gross savings.
9. **VM pot (C43):** spot/preemptible saves cloud VM, not DBU, and lives in `vm:<object>`. It does not
   reduce the object's DBU, but it is zero if an earlier lever removes the VM (C13 replaces the cluster
   with a warehouse, C34 moves to serverless) and shrinks in proportion to C04 rightsizing.
10. **Reconciliation with C45:** C06, C07 and C22 space out the producer without looking at consumers (30 min
    or C06's simulated cadence). When C45 knows the consumers' need for that producer (medium or high
    confidence) and the cadence assumed by the other check exceeds it, the other check's savings are set to
    zero before the cascade, with the `consumidor_limita` lock, the reason in the summary and the original
    value in `extra.c45` (`checks5.conciliar`, called during the scan).

The result shows the summed total, the cascade total, the overlap (what would be double-counted) and
per-check values.

## 3. Photon math

With Photon, DBU consumption per hour rises on the same node type (it is DBU consumption, not price
per DBU). The multiplier comes from the cloud adapter (`app/adapters`):

| Cloud | Jobs factor | All-purpose factor |
|---|---|---|
| AWS | 2.9 | 2.0 |
| GCP | 2.5 | 2.0 |
| Azure (generic adapter) | 2.5 | 2.0 |

Let `D` be the job's current DBU cost in the period, `V` the current VM cost, `f` the Jobs factor and
`r` the duration reduction with Photon. The cost with Photon is `D × f × (1 − r) + V × (1 − r)`. The
break-even point, the minimum duration reduction for total cost to drop, is:

```
r* = 1 − (D + V) / (D × f + V)
```

Examples: DBU only (`V = 0`) with `f = 2.5` gives `r* = 60%`; with `f = 2.9`, `r* ≈ 65.5%`; with
`V = D` and `f = 2.5`, `r* ≈ 42.9%`. The larger the VM share, the easier it is for Photon to pay off.
C16 shows the `C16.reducao_tempo` scenarios and uses `C16.reducao_tempo_referencia` for savings.

## 4. Checks

### C01 · All-purpose share of spend

- **Detects:** workspaces where spend on all-purpose SKUs exceeds the threshold.
- **Sources:** `billing_usage`, `list_prices` (`c01_gasto.sql`). The same data feeds the Overview spend
  indicators.
- **Threshold:** `C01.pct_all_purpose_alerta` = 40 (%).
- **Savings:** none (informational). Points to C02, which measures the production share.
- **Confidence:** high. **Effort:** medium.
- **Fix:** step by step only (informational guide).
- **Cascade:** last in the order; no value.

### C02 · Production running on all-purpose

- **Detects:** all-purpose clusters (`cluster_source` UI or API) running tasks from scheduled jobs
  (`JOB_RUN`) or external runs (`SUBMIT_RUN`, external orchestrator).
- **Sources:** `clusters` (including `policy_id` and the chargeback tag), `job_run_timeline`,
  `job_task_run_timeline`, `node_timeline` (uptime from the driver), `billing_usage`, `list_prices`
  (`c02_producao_all_purpose.sql`). On all-purpose, billing has no `job_id`; attribution is by cluster.
- **Thresholds:** `C02.horas_tarefa_minimas` = 2 (hours in the period), `C02.execucoes_minimas` = 5;
  `orquestrador_externo.regex_run_name` normalizes DAG names.
- **Cut by policy and area:** each finding carries the cluster's policy and area; the Overview groups
  findings by these two fields ("how much of self-service on all-purpose is workflows"). The
  `padroes.regex_policy_jobs` parameter marks the workflows policy (by name when the hub's policies API
  returns it, otherwise by id).
- **Savings:** `fraction = min(1, task hours ÷ uptime hours)` (0.5 without uptime data);
  `attributed cost = cluster cost × fraction`; `savings = attributed cost × (1 − Jobs ÷ AP ratio)`.
  Assumption: the same workload on job compute uses the same DBU hours, at the Jobs price.
- **Confidence:** high with uptime data and at least `geral.amostra_minima_dias` observed days; medium
  with fewer days; low without uptime. **Effort:** medium.
- **Fix:** the system-table finding is about the cluster and stays step by step (migration or DAG fix
  guide). External runs add the `SUBMIT_RUN` guardrail. Before migrating in bulk, the C33 guard-rails.
- **Live layer (hub):** jobs whose tasks use `existing_cluster_id` on an all-purpose cluster produce one
  finding per job, with the `migrar_job_compute` action (medium risk). Estimate, low confidence:
  DBU/h = 0.25 per vCPU (driver + workers, autoscale maximum); all-purpose hours per day = 24 without
  auto-termination, otherwise `min(24, runs/day × (duration + auto-termination) ÷ 60)`; job compute
  hours per day = `runs/day × (duration + 5 min startup) ÷ 60`; list prices
  `<TIER>_ALL_PURPOSE_COMPUTE` and `<TIER>_JOBS_COMPUTE` for the analyzed cloud, with the tier (PREMIUM,
  ENTERPRISE...) detected from the most frequent SKU prefix in billing (defaults 0.55 and 0.15 USD/DBU if a price is missing).
- **Cascade:** `job_compute` lever (the same as C32 on the same cluster; the larger one counts); base =
  monthly cluster cost.
- **Target (12/01):** classic job compute when the cluster or a run is marked as internal network
  (`padroes.regex_rede_privada`/`tag_rede_privada`) and there is no NCC; otherwise serverless is suggested, with classic
  job compute as the alternative. Short, frequent jobs on the cluster move to C61 (their savings leave C02).

### C03 · All-purpose without auto-termination

- **Detects:** active all-purpose clusters with no auto-termination or a value above the workspace
  limit.
- **Sources:** `clusters`, `node_timeline`, `billing_usage` (`c03_auto_termination.sql`).
- **Thresholds:** `C03.limite_dev_min` = 30 in workspaces whose name matches `C03.regex_workspace_dev`
  (dev, sandbox, explora, lab, poc); `C03.limite_padrao_min` = 60 elsewhere; `C03.cpu_ociosa_pct` = 3
  (a driver interval with user + system CPU below this counts as idle).
- **Savings:** `0.8 × idle hours × (cluster cost ÷ uptime hours)`. Conservative assumption: 80% of the
  measured idle hours go away, net of the time until shutdown.
- **Confidence:** medium (low without uptime). **Effort:** trivial.
- **Fix:** automatic with `definir_auto_termination` (low risk), proposing the workspace limit;
  guardrail for resources with a Terraform tag.
- **Live layer (hub):** all-purpose clusters visible through the API with auto-termination 0 or above
  `limite_padrao_min` produce a finding without value (low confidence), with the same action. Resolved
  when the value is between 1 and `limite_padrao_min`.
- **Cascade:** second lever; base = monthly cluster cost.

### C04 · Low-CPU clusters (rightsizing)

- **Detects:** clusters with low p95 CPU and enough samples.
- **Sources:** `node_timeline` (all nodes), `clusters`, `billing_usage` (`c04_cpu_baixa.sql`).
- **Thresholds:** `C04.cpu_p95_max` = 40, `C04.amostras_min` = 100, `C04.alvo_p95` = 60,
  `C04.reducao_max` = 0.5.
- **Savings:** `reduction = min(reducao_max, max(0, 1 − max(p95, 10) ÷ alvo_p95))`;
  `savings = cluster cost × reduction`. Assumption: cost drops in proportion to the reduction in nodes
  or node type, keeping p95 near the target.
- **Confidence:** medium. **Effort:** medium.
- **Fix:** step by step only (rightsizing; for streaming, test latency).
- **Cascade:** fourth lever on the cluster, after C02, C03 and C21; base = cluster cost.

### C05 · Warehouses with high auto-stop or classic

- **Detects:** active warehouses with auto-stop above the threshold or a type other than `SERVERLESS`.
- **Sources:** `warehouses`, `billing_usage` (`c05_warehouses.sql`).
- **Thresholds:** `C05.auto_stop_max` = 10 (min), `C05.economia_auto_stop` = 0.1,
  `C05.economia_serverless` = 0.15.
- **Savings:** `cost × (0.10 if auto-stop is high + 0.15 if not serverless)`. Assumptions: 10% of cost
  is idle waiting before auto-stop; 15% is the gain from moving to serverless.
- **Confidence:** low. **Effort:** trivial.
- **Fix:** automatic with `auto_stop_warehouse` (low risk) only when auto-stop is high; moving to
  serverless is step by step. Resolved when auto-stop is between 1 and `auto_stop_max`.
- **Cascade:** fifth lever; base = monthly warehouse cost.

### C06 · Cost of near real time (frequency)

- **Detects:** jobs with many runs per day, continuous ones or up 20 h a day or more, and **costly
  medium-frequency** jobs (for example, every 50 minutes).
- **Sources:** `job_run_timeline`, `job_task_run_timeline`, `node_timeline`, `jobs`, `billing_usage`
  (`c06_frequencia.sql`).
- **Thresholds:** `C06.execucoes_min` = 48 (runs per day); medium frequency: `C06.execucoes_min_caro` =
  12 per day **and** job cost in the period ≥ `C06.custo_minimo_usd` = 300; uses `C07.fator_partida` = 1.3.
- **Savings:** base = direct job cost (job compute, serverless) + the all-purpose share by task hours ×
  Jobs ÷ AP ratio (already net of the C02 migration). Continuous counts as at least 288 runs per day.
  Simulation: `fraction = min(1, new ÷ current × fator_partida + new × 4 min ÷ 1440)` for the 30, 60 and
  120-min cadences (48, 24 and 12 per day). Savings use the first cadence below the current frequency
  that lowers cost (with startup, 29 → 24 per day does not; the 120-min cadence does). Assumption: cost
  is proportional to runs, with startup.
- **Medium frequency:** the text points to the performance levers when the cadence is a requirement
  (C19, C16 and C25).
- **Confidence:** medium. **Effort:** medium.
- **Fix:** step by step only; frequency is a business decision. Locked for bundle jobs.
- **Cascade:** "frequency" lever (with C07 and C22), already net; grouped under `job:<id>`.

### C07 · Tables updated far more often than read

- **Detects:** tables with 48 or more writes per day, up to `leituras_dia_max` reads per day and many
  writes per read. When writes come from a few-minute streaming job, the finding is reported as C22.
- **Sources:** `table_lineage` (writes, direct reads, readers, dashboards and Genie), `jobs`,
  `pipelines`, `job_task_run_timeline`, `node_timeline`, `billing_usage` (`c07_tabelas.sql`). Also
  feeds the Tables and pipelines tab.
- **Thresholds:** `C07.escritas_por_leitura_alerta` = 50, `C07.leituras_dia_max` = 4,
  `C07.fator_partida` = 1.3; the read window comes from `C08.janela_dias` = 90.
- **Savings:** producer cost (direct from billing plus all-purpose allocation by task hours) divided by
  the tables it writes; base = that share minus the all-purpose part × (1 − ratio); savings = base −
  simulated base every 30 minutes (same formula as C06). Assumptions: simple allocation across the
  producer's tables and cost proportional to runs.
- **Confidence:** medium. **Effort:** medium.
- **Fix:** step by step only (lower the frequency).
- **Left out of lineage:** internal tables (names starting with `__`, `event_log_*` and `__databricks_internal`
  catalogs). The Tables tab stores up to 3,000 tables (the most expensive unread ones first, up to 2/3) plus 50 per
  workspace; the indicators use the totals from before the cut (`tabelas_totais`).
- **Cascade:** "frequency" lever, already net; grouped under `job:<producer id>`, together with C06.

### C08 · Tables written and not read

- **Detects:** tables with no reads in the window and writes on enough days.
- **Sources:** the same as C07.
- **Thresholds:** `C08.janela_dias` = 90, `C08.dias_com_escrita_minimos` = 5.
- **Savings:** the C07 base (the share of producer cost attributed to the table, net of the C02
  migration). Assumption: turning off the table's producer removes that share. Lineage does not see
  direct reads from storage; confirm with the owner.
- **Confidence:** medium. **Effort:** low.
- **Fix:** automatic with `quarentena_tabela` (low risk): tag `les_quarentena=<date>` and comment;
  does not revoke access or delete. Resolved when the tag or comment is present.
- **Cascade:** sixth lever, already net; grouped under `tabela:<name>`.

### C09 · Data Classification by catalog

- **Detects:** catalogs whose Data Classification cost is above the minimum, with the tables created and
  dropped in the catalog and how many names carry a date ("snapshot" tables: a new name every day).
- **Sources:** `billing_usage` (`billing_origin_product = DATA_CLASSIFICATION`, cost per
  `usage_metadata.catalog_id`), `audit` (`unityCatalog`: `createTable`, `deleteTable` and `getCatalog`,
  which carries the catalog id) (`c09_data_classification.sql`). **Unity Catalog events arrive with
  `workspace_id = '0'` (account level)**; the source workspace is `request_params['workspace_id']`.
  Source views that filter by workspace must not drop `workspace_id = '0'`.
- **Three-step run (11/30):** (1) `c09_dc_custo.sql` reads billing only and finds the workspaces and catalogs whose
  cost is above the minimum; with none, the audit is not read. (2) `c09_dc_nomes.sql` names each catalog with cost from
  `getCatalog` over a short window (`C09.dias_nomes_catalogo`; a classified catalog is read every day). (3)
  `c09_data_classification.sql` counts table creations and drops only in the workspaces and catalogs with cost, over the
  last `C09.dias_criacoes` days (the snapshot ÷ names and creations ÷ name ratios do not depend on the window), in
  batches of `C09.lote_workspaces` (most expensive first; the scan dominates, so the default is a single batch). Each
  query has its own timeout (`C09.timeout_lote_s`; the query is cancelled on the warehouse) and the check has a total
  budget (`C09.orcamento_s`). Whatever fails or does not fit does not break the check: the catalogs come out with the
  billing cost only, flagged "Partial analysis", low confidence and zero savings, and the check shows as "partial" on the
  Overview. Measured on a large account (200 workspaces, ~100 M Unity Catalog events a day): the old single query went
  past 240 s; the three steps took 139 s in the "all" analysis, with no partial result.
- **Parameters:** `padroes.regex_sandbox` (the installation's exploration catalogs; empty disables it)
  and `padroes.regex_safra` (name with a date).
- **Thresholds:** `C09.custo_minimo_usd` = 100 (in the period), `C09.fracao_safra_alta` = 0.3 (dated
  names ÷ distinct names), `C09.recriacoes_por_nome` = 3 (creations ÷ distinct names), `C09.lote_workspaces` = 500,
  `C09.timeout_lote_s` = 240, `C09.orcamento_s` = 420, `C09.dias_nomes_catalogo` = 2, `C09.dias_criacoes` = 7.
- **Savings:** sandbox catalog: 100% of the catalog's cost (taken out of scope; medium confidence);
  catalog with snapshot tables above the threshold: `cost × snapshot share` (low confidence, since
  billing only attributes cost per catalog); otherwise zero. Assumption: curated catalogs keep their cost.
- **Why not "replace `DROP` + `CREATE` with `CREATE OR REPLACE`":** recreating with the same name and
  columns normally reuses the classification. Cost comes from new names and changing columns. The
  recreation signal (many creations per name) only shows in the text, without savings.
- **Effort:** medium. **Fix:** step by step only (exclude schemas with `excluded_schemas` in the UI or
  the Data Classification API; replace snapshot tables with one table and a date column).
- **Cascade:** its own lever; grouped under `dc:<workspace>:<catalog_id>`.

### C10 · Spend without the chargeback tag

- **Detects:** the share of each workspace's spend without the `tag_chargeback.chave` tag, and the most
  expensive resources without it.
- **Sources:** `billing_usage` (`custom_tags`), `jobs`, `clusters` (`c10_sem_tag.sql`).
- **Thresholds:** a workspace finding when 5% or more of spend is untagged (medium severity from 20%);
  per-resource findings for resources costing `C10.custo_minimo_recurso_usd` = 50 or more in the
  period, up to `C10.max_recursos` = 40.
- **Savings:** none (governance).
- **Confidence:** high. **Effort:** medium (workspace) or trivial (resource).
- **Fix:** automatic with `aplicar_tag` (low risk) on jobs and all-purpose clusters, with a value from
  `tag_chargeback.valores`; guardrail for bundle jobs. A mandatory-tag policy is step by step.
- **Cascade:** not included (no value).

### C12 · Tables without Predictive Optimization

- **Detects:** schemas with managed tables and no predictive optimization operation in 30 days, and
  external tables grouped by schema (they do not support PO).
- **Sources:** `table_metrics_history` (latest snapshot), `predictive_optimization_operations_history`,
  `information_schema_tables` (`c12_po_externas.sql`). Findings are attached to the hub workspace,
  because the data is metastore-level.
- **Thresholds:** `C12.gb_minimo` = 1 (managed schemas below it are left out) and `C12.limite` = 50 (the largest
  schemas of each type, because the storage sources and `information_schema` cover the whole metastore).
- **Savings:** none.
- **Confidence:** medium (managed) or high (external). **Effort:** trivial or medium.
- **Fix:** managed: automatic with `predictive_optimization` (low risk) on the schema; resolved when the
  schema is `ENABLE`. External: step by step with `ALTER TABLE … SET MANAGED` (DBR 17.3 LTS+ or
  serverless; owner or `MANAGE`; stop scheduled `OPTIMIZE`; restart streams reading or writing the
  table; rollback with `UNSET MANAGED` within the documented window) and then the predictive
  optimization action on the schema. Automatic: no (it copies data and restarts streams; medium risk).
- **Cascade:** not included (no value).

### C14 · Failing jobs

- **Detects:** level 1, jobs with 0% success in the period (and a last run that did not succeed) that
  are still scheduled, or, if the installation turns the rule on, with `C14.falhas_consecutivas`
  consecutive failures since the last success; level 2, jobs with success below the threshold. Jobs
  paused **without** the `les-pausado` tag (paused by the customer's own process) show as informative,
  with the cost the pause already avoids (average cost per day with runs × 30), so the app does not
  duplicate what the customer already does.
- **Sources:** `job_run_timeline` (final row of each `JOB_RUN` run), `jobs`, `billing_usage`
  (`c14_jobs_falhando.sql`).
- **Thresholds:** `C14.execucoes_minimas` = 5, `C14.pct_sucesso_nivel2` = 50,
  `C14.triggers_agendados` = CRON, PERIODIC, FILE_ARRIVAL, CONTINUOUS, TABLE,
  `C14.falhas_consecutivas` = 0 (off; the installation sets it, for example 3).
- **Savings:** level 1 = the job's full cost (every run spends without delivering data); under the
  consecutive-failure rule, `cost × (1 − success)`. Level 2 = `cost × (1 − success) × 0.5`. Assumption:
  half of the failure cost is avoidable. Customer pause: no savings (already realized).
- **Confidence:** high (level 1) or medium (level 2). **Effort:** trivial or medium.
- **Fix:** level 1, automatic with `pausar_job` (low risk). Guardrails: bundle or Terraform job, no
  Databricks schedule, already paused (no finding is produced at all), a recent success on re-read and
  `run_job` dependencies not acknowledged. It generates the owner notice. Level 2: step by step
  (investigate failures). Resolved when the schedule is `PAUSED`.
- **Cascade:** not in the order (applied last); grouped under `job:<id>`.

### C15 · External runs (SUBMIT_RUN)

- **Detects:** an inventory of `SUBMIT_RUN` runs per DAG (normalized name), with hours, failures and
  clusters used.
- **Sources:** `job_run_timeline`, `job_task_run_timeline` (`c15_submit_run.sql`).
- **Thresholds:** `C15.execucoes_minimas` = 5; `orquestrador_externo.regex_run_name`.
- **Savings:** none; feeds C02.
- **Confidence:** high. **Effort:** medium.
- **Fix:** step by step only, with the `SUBMIT_RUN` guardrail (the fix belongs in the DAG code).
- **Cascade:** not included (no value).

### C16 · Jobs without Photon (cost vs. benefit)

- **Detects:** jobs on classic job compute without Photon, with long runs.
- **Sources:** `billing_usage` (`product_features.is_photon`, `is_serverless`, Jobs SKUs),
  `job_run_timeline` (successful runs), `jobs` (`c16_photon.sql`).
- **Thresholds:** `C16.duracao_minima_min` = 10, `C16.execucoes_minimas` = 3,
  `C16.reducao_tempo` = [0.3, 0.5, 0.7], `C16.reducao_tempo_referencia` = 0.5.
- **Savings:** per the section 3 math; savings = `max(0, current cost − Photon cost in the reference
  scenario)`. From system tables only DBU is known (`V = 0`), so the calculation is conservative and the
  break-even point is `1 − 1/f`. Assumption: the duration reduction is a scenario, not a measurement;
  measure one run.
- **Confidence:** low. **Effort:** low.
- **Fix:** automatic with `ligar_photon` (medium risk, mandatory approval). Guardrails: bundle or
  Terraform, job without classic job compute, Photon already on, node type without Photon support.
- **Live layer (hub):** jobs with job clusters without Photon and at least one successful run of the
  minimum duration (in demo, also those tagged `les_demo=true`). D and V are estimated: DBU/h = 0.25 per
  vCPU and VM from the adapter's reference price. Resolved when every job cluster uses `PHOTON`.
- **Cascade:** tenth lever; base = current cost (D + V).

### C19 · Spark Declarative Pipelines candidates (detection only)

- **Detects:** jobs with at least `pontos_minimos` of these four signals: uses all-purpose; continuous
  or more than `horas_30d` hours per 30 days; three or more tasks with dependencies; failures in the
  period.
- **Sources:** `clusters`, `job_run_timeline`, `job_task_run_timeline`, `job_tasks`, `jobs`; for
  reprocessing, `table_lineage` (tables the job writes), `table_metrics_history`, `node_timeline` and
  `billing_usage` (`c19_sdp.sql`).
- **Thresholds:** `C19.pontos_minimos` = 2, `C19.horas_30d` = 600; `C19.gb_por_hora_padrao` = 50 and
  `C19.reducao_cenarios` = 10%, 20% and 30%.
- **Savings:** none. SDP savings are incremental and can be negative; the fixed recommendation is a
  measured pilot.
- **One-off reprocessing cost:** size of the tables the job writes ÷ throughput × the job's cost per
  task hour (direct + all-purpose share). Measured throughput = table growth ÷ task hours, only for
  batch and when it is not far below the assumption (in continuous jobs the cluster waits for data and
  the input rate understates capacity); otherwise the assumption. Payback = one-off cost ÷ (job monthly
  cost × reduction scenario). The text recommends starting with new processes or one slice.
- **Confidence:** low. **Effort:** high.
- **Fix:** step by step only.
- **Cascade:** not included (no value).

### C21 · Pools with idle instances

- **Detects:** pools with `min_idle_instances` above zero that keep unused VM hours.
- **Sources:** `instance_pools`, `clusters` (worker pool), `node_timeline` (`c21_pools.sql`); VM price
  from the cloud adapter.
- **Threshold:** `C21.minimo_horas_ociosas` = 24.
- **Savings:** `idle hours = min_idle × 24 × days − node hours in use`; `savings = idle hours × VM price
  per hour` (the adapter's `preco_vm(node_type, regiao)`). This is cloud VM cost, not DBU. Without a
  price for the node type, savings are zero.
- **Confidence:** medium with a VM price, low without. **Effort:** low.
- **Fix:** step by step only.
- **Cascade:** third lever; base = kept hours × price; grouped under `pool:<id>`.

### C22 · Continuous streaming into a rarely read table

- **Detects:** within the C07 analysis, tables with `C22.escritas_dia_min` or more writes per day and up
  to `C22.leituras_dia_max` reads per day. They must also meet the C07 conditions.
- **Sources, savings, confidence and fix:** the same as C07 (step by step; the recommendation is to run
  triggered at the read cadence).
- **Thresholds:** `C22.escritas_dia_min` = 288 (every 5 min), `C22.leituras_dia_max` = 4.
- **Cascade:** "frequency" lever, already net; the largest of C06, C07, C22 and C45 for the same producer
  counts. `custo_ref` is `job:<id>` or `pipeline:<id>` by producer type (the same key as C45 and C41).

### C24 · MERGE inflating storage

- **Detects:** managed tables where time travel plus vacuumable bytes exceed a multiple of active data.
- **Sources:** `table_metrics_history`, latest snapshot (`c24_storage.sql`). Findings attached to the
  hub workspace.
- **Thresholds:** `C24.gb_minimo` = 10 (active GB), `C24.razao_minima` = 2, `C24.usd_gb_mes` = 0.023.
- **Savings:** `(time travel GB + vacuumable GB) × 0.023 × 0.8` per month. Assumptions: standard object
  storage price and 80% of the excess recoverable.
- **Confidence:** medium. **Effort:** medium.
- **Fix:** step by step only (deletion vectors, liquid clustering, retention).
- **Cascade:** twelfth lever; grouped under `tabela:<name>`, together with any C08 on the same table.

### C46 · Idle tables (no writes and no reads)

- **Detects:** managed or external metastore tables with no writes and no reads in lineage (from any workspace, view
  reads included) in the window, and no change in `information_schema` over that time. Complements C08, which only sees
  tables that are still written: this covers what nobody writes or reads, which is what an inventory-based "unread
  tables" dashboard usually measures.
- **Sources:** `information_schema.tables`, `table_lineage` and `table_metrics_history`, latest snapshot of each table in
  the 7 days up to the last one (`c46_tabelas_paradas.sql`). Internal catalogs, names starting with `__` (synced tables,
  materializations), `event_log_*`, federated tables and shallow clones are left out. Findings attached to the hub
  workspace.
- **Thresholds:** `C46.janela_dias` = 90, `C46.gb_minimo` = 1 (managed only; unsized external tables are included),
  `C46.max_tabelas` = 300 (largest first; the total is in the evidence).
- **Savings:** `GB × cloud storage price` per month (`C24.usd_gb_mes_por_cloud`, without the Databricks discount).
  External tables have no metric in `system.storage` and come out unvalued. Storage only: producer compute is C08's.
- **Confidence:** low (archives, regulatory data and reads through Delta Sharing or directly from storage do not show in
  lineage). **Effort:** low.
- **Fix:** table quarantine (tag), approval only; archiving or dropping is up to the owner.
- **Cascade:** last storage lever; grouped under `storage:<table>`.

### C32 · Streaming on a shared all-purpose cluster

- **Detects:** all-purpose clusters up almost all the time that serve notebook-started streams (no job
  tasks), candidates for a continuous job with one task per stream.
- **Sources:** `clusters`, `node_timeline` (uptime and CPU from the driver), `audit` (`notebook`:
  `runCommand` and `attachNotebook`, with `clusterId`, `notebookId` and `commandText`; requires verbose
  audit logs), `table_lineage` (`entity_type = NOTEBOOK`), `job_task_run_timeline`, `billing_usage`,
  `list_prices` (`c32_streaming_all_purpose.sql`). A notebook counts as a stream if its code has
  `readStream`, `writeStream`, `awaitTermination` or `trigger(`, or if it writes a table
  `escritas_dia_min` times a day or more.
- **Thresholds:** `C32.fracao_ligado_min` = 0.8, `C32.streams_min` = 2, `C32.escritas_dia_min` = 48,
  `C32.fracao_job_max` = 0.2 (job hours ÷ uptime; above that it is C02).
- **Savings:** `all-purpose DBU × (AP price − Jobs price)` on the same plan and cloud, from
  `list_prices` (without prices, `cost × (1 − Jobs ÷ AP ratio)`). Assumptions: same size and same VM,
  so VM cost and processing time do not change.
- **Confidence:** medium. **Effort:** medium.
- **Fix:** step by step only (high risk for automatic: it stops and restarts streams). The guide gives
  the continuous job definition (one task per notebook, shared `job_cluster_key` with the current
  spec), one job per criticality group and pausing one table with `tasks[].disabled`. The
  `migrar_job_compute` action does not apply because there is no job.
- **Cascade:** same lever as C02 (`job_compute`) on the same `cluster:<id>`; the larger one counts.

### C38 · Compute inventory by cluster and job

- **Detects:** nothing; it is informative. Lists every cluster with usage in the period: size (driver
  and fixed or autoscale workers), node types, runtime, policy, access mode, auto-termination, uptime,
  average and p95 CPU, memory, jobs using it and DBU cost.
- **Sources:** `clusters`, `node_timeline`, `job_task_run_timeline`, `billing_usage`, `list_prices`
  (`c38_inventario_compute.sql`).
- **Threshold:** `C38.custo_minimo_job_usd` = 50 (job clusters only above that in the period, so
  thousands of ephemeral clusters are not listed).
- **Savings:** not applicable; it feeds C04, C32 and C02.
- **Where it shows:** the **Compute** tab (filter by workspace and type) and the
  `/api/export/inventario.csv` export (up to 2,000 clusters, most expensive first). The Overview check
  list shows the number of rows.

### C13 · SQL-only load on all-purpose → SQL warehouse

- **Detects:** all-purpose clusters where most executed time is SQL, or with several users who only
  run SQL, candidates for a serverless SQL warehouse.
- **Sources:** `audit` (`notebook.runCommand` with `commandLanguage`, `executionTime` and `clusterId`;
  **requires verbose audit logs**), `clusters`, `node_timeline` (uptime), `billing_usage`, `list_prices`
  (`c13_sql_em_all_purpose.sql`). Active SQL hours = 10-minute windows with at least one SQL command.
  Without verbose audit logs the check returns no rows.
- **Thresholds:** `C13.comandos_min` = 20; `C13.fracao_sql_min` = 0.8 (replace the cluster) or
  `C13.usuarios_so_sql_min` = 3 (shrink the cluster).
- **Savings:** current cluster cost (DBU + VM; VM measured from `cloud_infra_cost` when available,
  otherwise `preco_vm × uptime × (1 + minimum workers)`) − estimated warehouse
  (`active SQL hours × (1 + C13.folga_auto_stop) × C13.dbu_h_warehouse × SQL Serverless price`).
  Assumptions: auto-stop slack 0.2; 12 DBU/h (Small). When only part of the users are SQL-only, savings
  are a range from zero to `cost × SQL share − warehouse`, with the central point at
  `C13.reducao_parcial` = 0.5 (low confidence). The SQL Serverless DBU costs more than all-purpose; the
  finding shows the whole bill and has no savings when the warehouse comes out more expensive.
- **Confidence:** medium (replace) or low (shrink, or no VM price). **Effort:** medium.
- **Fix:** step by step only (serverless warehouse with auto-stop, `CAN_USE` for the group, switch in
  the notebook or in Power BI/AI/BI).
- **Cascade:** after C02, on the same `cluster:<id>`.

### C33 · Jobs without guard-rails (timeout, duration, size)

- **Detects:** jobs without `timeout_seconds` and without a `RUN_DURATION_SECONDS` health rule that
  already had an anomalous run (very long or several times their median) or use a large job cluster. A
  precondition for giving business areas autonomy (workflows on job compute) without losing control.
- **Sources:** `jobs` (`timeout_seconds`, `health_rules`, `tags`, `trigger_type`), `job_tasks`
  (`timeout_seconds`), `job_run_timeline`, `job_task_run_timeline`, `clusters` (job clusters),
  `billing_usage` (`c33_guardrails_jobs.sql`). Continuous jobs are left out of the duration rule.
- **Thresholds:** `C33.horas_max_alerta` = 8, `C33.fator_mediana` = 3 (with at least
  `C33.execucoes_min` = 5 runs and a max ≥ 1 h), `C33.workers_alerta` = 16.
- **Savings:** none. The cost of the hours above `factor × median` shows as **cost at risk**
  (`job cost × excess hours ÷ total hours`), not as guaranteed savings.
- **Confidence:** medium. **Effort:** low.
- **Fix:** step by step only, three ways: a duration health rule (`factor × median`, rounded up to 10
  min) notifying the owner, with a timeout at twice that (generated JSON); a compute policy for
  self-service (worker cap, node types, mandatory area tag; generated JSON); and a budget policy per
  area (C36). The health rule only notifies and is a low-risk automatic action candidate for Phase 2;
  the timeout is medium risk because it can stop a legitimate run.
- **Cascade:** no value; grouped under `job:<id>`.

### C34 · Classic jobs that are serverless candidates

- **Detects:** jobs on classic job compute with short runs (startup weighs), low CPU or time paid
  without a task, candidates for serverless; locked for jobs that need private networking.
- **Sources:** `billing_usage` (`billing_origin_product = JOBS`, not serverless), `job_run_timeline`
  (runs), `job_task_run_timeline`, `clusters` (`cluster_source = JOB`), `node_timeline`, `jobs`
  (`c34_serverless_jobs.sql`). `node_timeline` only covers time with nodes up (provisioning does not
  show): the no-task share is a floor.
- **Parameters:** `padroes.regex_rede_privada` (job name) and `padroes.tag_rede_privada` (job tag): the
  finding becomes "blocked" (informative severity, no savings) until serverless connectivity exists
  (NCC with Private Link/PSC).
- **Thresholds:** `C34.execucoes_min` = 5 and at least one signal: `C34.min_execucao_max` = 15 cluster
  minutes per run, `C34.cpu_p50_max` = 20% or `C34.fracao_sem_tarefa_min` = 0.3.
- **Savings (always a range):** classic cost = DBU + VM (`preco_vm × cluster hours × nodes`). Range from
  `−C34.perda_max` (30%) to `+C34.ganho_max` (40%) of the classic cost; the central point rises with the
  number of signals (0 to 3): `−loss + (gain + loss) × signals ÷ 3`, and only counts savings when it is
  positive (2 or 3 signals). "Estimate" badge and an A/B recommendation with one job.
- **Confidence:** low. **Effort:** low.
- **Fix:** step by step only (replace `job_clusters` with an `environment` in the bundle or the UI; the
  area's budget policy, C36). Automatic: Phase 2 ("move job to serverless", medium risk).
- **Cascade:** after C04 and before frequency, on the same `job:<id>`.
- **Network (12/01):** with `padroes.ncc_serverless` = true the network does not block. Blocked with short runs
  or time without a task: extra caveat suggesting an instance pool (C61 step-by-step).

### C36 · Budget per area and serverless without budget policy

- **Detects:** areas (chargeback tag values) whose current-month spend projected to month end exceeds
  the configured budget, and areas with serverless usage without a budget policy (that spend does not
  show per area in account budgets).
- **Sources:** `billing_usage` (`custom_tags`, `product_features.is_serverless`,
  `usage_metadata.budget_policy_id`), `list_prices` (`c36_budget_area.sql`). It looks at the **current
  month through yesterday**, regardless of the scan period.
- **Parameter:** `orcamentos` (area → monthly amount **in the installation currency**), editable in the
  Admin tab (`orcamentos.<area>`). List spend is converted with discount and exchange rate in Python
  before comparing.
- **Thresholds:** `C36.projecao_alerta` = 0.9 (projection ÷ budget: alert), `C36.consumo_critico` = 1.0
  (month-to-date ÷ budget: critical), `C36.fracao_sem_policy_min` = 0.1 (serverless without budget policy
  ÷ the area's serverless). Linear projection: `month-to-date ÷ elapsed days × days in month`.
- **Savings:** none (prevents overruns). Severity from the budget: high if already exceeded, medium if
  the projection passes the alert, low for governance only.
- **Fix:** step by step only (a budget policy per area with the tag; a budget with an email alert in the
  account console; requires an account admin). Cutting spend when the budget is reached is not a native
  feature: the guide describes combining it with C14/C33 and makes clear it is the customer's decision.
- **Cascade:** no value; grouped under `area:<value>`.

### C35 · Streaming ingestion cost (Zerobus × Lakeflow Connect)

- **Detects:** entry-layer tables written at high frequency, with the producer, writes per day, GB/day
  (table growth) and the allocated producer cost, next to the simulated cost of Zerobus Ingest and
  Lakeflow Connect. It is the "Databricks side" of the Kafka/Debezium × Zerobus × Lakeflow Connect bill.
- **Sources:** `table_lineage`, `table_metrics_history` (managed), `job_task_run_timeline`,
  `node_timeline`, `billing_usage`, `list_prices` (`c35_ingestao_streaming.sql`). Producer cost adds the
  direct billing (job compute, pipeline) and the all-purpose share by task hours (as in C06). With a
  single size snapshot, GB/day is unknown.
- **Parameter:** `padroes.regex_camada_ingestao` (default `(raw|bronze)`).
- **Thresholds and assumptions:** `C35.escritas_dia_min` = 48; `C35.dbu_por_gb` = 0.143 (Zerobus, Jobs
  Serverless); `C35.kafka_usd_mes` and `C35.debezium_usd_mes` = 0 until the installation sets them
  (allocated across tables by GB/day); Lakeflow Connect: `C35.gateway_dbu_h` = 1 and
  `C35.gateway_vm_usd_h` = 0.4 (classic 24/7 gateway, allocated) and `C35.lfc_dbu_por_gb` = 0.1
  (serverless pipeline).
- **Columns:** current = allocated producer + Kafka + Debezium; Zerobus = `GB/day × days × dbu_por_gb ×
  Jobs Serverless price + Debezium`; Lakeflow Connect = allocated gateway + `GB/day × days ×
  lfc_dbu_por_gb × Jobs Serverless price`. **Never a single savings figure**; informative severity.
- **Confidence:** low. **Effort:** high.
- **Fix:** informative + a POC guide (Zerobus with Debezium Server; Lakeflow Connect with CDC already on).
- **Cascade:** no value; grouped under `tabela:<name>`.

### C25 · Small partitioning → Liquid Clustering

- **Detects:** partitioned tables with a small average file or too small to partition, ordered by how
  much they are read, as slices for Liquid Clustering.
- **Sources:** `information_schema_columns` (`partition_index`; new source), `table_metrics_history`
  (managed), `table_lineage` (`c25_particionamento.sql`). `information_schema.columns` covers the whole
  metastore: on a large account the query takes a few minutes (600 s limit per query). In the demo,
  `checks_desligados.real: [C25]` avoids that time in live real-source scans.
- **Thresholds:** `C25.mb_por_arquivo_max` = 32, `C25.gb_min_particionar` = 1, `C25.limite` = 100.
- **Savings:** qualitative (faster reads, fewer files); no value. Low confidence.
- **Effort:** medium. **Fix:** step by step only (`ALTER TABLE … CLUSTER BY (…)` or `CLUSTER BY AUTO`
  on managed and `OPTIMIZE … FULL`), with the one-off rewrite cost. Automatic: no (it rewrites data).
- **Cascade:** no value; grouped under `tabela:<name>`.

### C39 · Workspace purpose (configuration, not a finding)

- **What it is:** each workspace classified as production, development, sandbox, BI, AI/Apps or mixed. It
  produces no finding: it runs before the other checks and calibrates thresholds and severity.
- **Sources:** `billing_usage` (spend mix per product and people with their own spend in
  `identity_metadata.run_as`), `job_run_timeline` (scheduled × manual runs by `trigger_type`),
  `workspaces_latest` (`c39_proposito.sql`).
- **Classification:** the name first (`padroes.regex_workspace_sandbox`, `regex_workspace_desenvolvimento`,
  `regex_workspace_producao`); then spend: AI/Apps (serving, vector search, AI functions, agents, Apps,
  Lakebase) ≥ `C39.frac_dominante` (0.6); BI (SQL, Genie) ≥ 0.6; batch (jobs, pipelines) ≥ 0.6 with
  `C39.frac_agendado_min` (0.8) of runs scheduled = production; interactive ≥ `C39.frac_interativo_min`
  (0.5) = sandbox with `C39.usuarios_sandbox_min` (5) or more people, otherwise development; the rest, mixed.
- **Admin:** `propositos.<workspace_id>` in the Admin tab confirms or changes the purpose (recorded with
  who, when and why); "automatico" goes back to the inferred one.
- **Where it shows:** in the workspace picker (`proposito`, `proposito_sugerido`, `proposito_fonte`), on
  each finding (`workspace_proposito`) and in the finding detail.
- **Calibrates:** C03's auto-termination limit (`limite_dev_min` in development and sandbox, also in the
  live layer; without a purpose, C03's regex); C40's idle assumption (`C40.premissa_ociosa`); and severity
  per purpose (`C39.ajuste_severidade`, e.g. +1 level for C14, C33, C02 and C42 in production and for C03,
  C40, C18 and C43 in dev and sandbox). The original severity stays in `extra.severidade_base`.

### C41 · Scheduled serverless in performance optimized mode

- **Detects:** serverless jobs with a scheduled trigger (`CRON`, `PERIODIC`, `FILE_ARRIVAL`, `TABLE`) and
  triggered pipelines with cost in `product_features.performance_target = 'PERFORMANCE_OPTIMIZED'`. Jobs
  without a schedule (manual or API triggers, which usually have a startup deadline) and continuous
  pipelines are excluded.
- **Sources:** `billing_usage`, `list_prices`, `jobs`, `pipelines`, `job_run_timeline`
  (`c41_serverless_performance.sql`).
- **Thresholds:** `C41.custo_minimo_usd` = 50; `C41.economia_standard` = [0.1, 0.25, 0.4] and
  `C41.referencia` = 0.25; `C41.tag_sla` = `sla` (lock).
- **Savings:** the documentation says standard mode uses fewer DBUs, with no fixed number: a 10% to 40%
  range of the cost, central point 25% (assumption), with an A/B recommendation (`run-now` with
  `performance_target = STANDARD`). Low confidence. Low effort.
- **Fix:** step by step and, for jobs, the `modo_performance_standard` action (medium risk, approval): only
  the `performance_target` field via `jobs/update`, rollback to the value read; locks for Asset Bundle,
  Terraform, SLA, classic compute, no schedule and `les_demo` in demo mode. Pipelines: step by step only.
- **Cascade:** after C34, on `job:<id>` or `pipeline:<id>`.

### C42 · Spend anomalies and spikes by workspace × product

- **Detects:** days in the recent window when a product's cost in a workspace went above `fator` × the
  baseline average **and** `desvios_min` standard deviations **and** the daily minimum; a new product (no
  baseline) qualifies if above the minimum. The drill-down lists the 5 resources that grew the most on
  the spike days.
- **Sources:** `billing_usage`, `list_prices` (`c42_anomalia_gasto.sql`, `c42_recursos.sql`).
- **Thresholds:** `C42.janela` = 7, `C42.dias_base_min` = 14, `C42.periodo_dias` = 35 (minimum period of
  the check), `C42.custo_dia_min_usd` = 100, `C42.fator` = 2, `C42.desvios_min` = 3, `C42.alerta_alta_usd` = 1000.
- **Savings:** none. The cost above baseline shows as cost at risk; out of the cascade and the matrix.
- **Fix:** alert and investigation (guide with a detail query and a scheduled alert). No automatic action.

### C18 · Reserved-capacity Model Serving with no demand (brought forward)

- **Detects:** reserved-capacity endpoints (provisioned throughput, custom CPU/GPU model, feature serving)
  with cost and no request in the period. Pay-per-token and batch are excluded (they do not bill idle).
- **Sources:** `billing_usage` (`product_features.serving_type`, `model_serving.offering_type`,
  `usage_metadata.endpoint_id`) and, optional, `served_entities` (minimum scale) and `endpoint_usage`
  (requests) (`c18_serving_custo.sql`, `c18_serving_config.sql`, `c18_serving_uso.sql`).
- **Request log:** `endpoint_usage` only logs endpoints with usage tracking (AI Gateway) on. Requests for
  the endpoint in the last 90 days prove the log; without them, zero requests proves nothing.
- **Savings:** with the log proven, 100% of the cost (delete or scale to zero), medium confidence; without
  the log or without the `system.serving` tables, a low-confidence alert with no value.
- **Fix:** step by step only (scale-to-zero, `min_provisioned_throughput = 0` or delete). Never automatic
  (cold start).
- **Cascade:** `serving:<id>`, same lever as C40 ("scale to zero").

### C40 · Resources that do not scale to zero

- **Detects:** warehouses with `min_num_clusters > 1` or classic billed in ≥ `frac_horas` of hours;
  reserved-capacity serving without scale-to-zero (minimum scale > 0, or unknown configuration with
  continuous billing); always-on Lakebase compute (`COMPUTE_NODE_ALWAYS_ON_MIN` or continuous billing);
  pools with `min_idle_instances > 0`.
- **Sources:** `billing_usage` (billed hours per resource, each hour counted once), `warehouses`,
  `instance_pools` and, optional, `query_history` (hours with queries), `served_entities` and
  `endpoint_usage` (`c40_sempre_ligado.sql`, `c40_demanda_warehouse.sql`, `c40_pools.sql` and C18's).
- **Thresholds:** `C40.frac_horas` = 0.95, `C40.custo_minimo_usd` = 100, `C40.premissa_ociosa` per purpose
  (0.5 in development and sandbox; 0 elsewhere).
- **Savings:** `cost × factor × idle share`. Idle share = 1 − hours with demand ÷ hours up (measured) or
  the purpose assumption; factor = `(min − 1) ÷ min` for a warehouse with minimum > 1, otherwise 1. Pools:
  no value (the savings are in the same pool's C21). A warehouse with no row in `compute.warehouses` is
  skipped.
- **Fix:** step by step; warehouse with minimum > 1: the `min_clusters_warehouse` action (low risk,
  `min_num_clusters → 1` with the full spec, rollback). Serving and Lakebase: step by step only.
- **Cascade:** before C04, C44 and C05; same lever as C18 on the same endpoint.

### C43 · On-demand workers where spot/preemptible fits

- **Detects:** classic clusters (UI, API and job clusters aggregated per job) with on-demand workers
  (on-demand `availability` or `first_on_demand` above the workers) and DBU cost in the period. Clusters
  of continuous jobs and jobs with the SLA tag are excluded.
- **Sources:** `clusters` (`aws_attributes`, `azure_attributes`, `gcp_attributes`), `billing_usage`,
  `node_timeline`, `job_task_run_timeline`, `jobs` (`c43_spot.sql`).
- **Per-cloud adapter:** AWS `SPOT_WITH_FALLBACK` and Azure `SPOT_WITH_FALLBACK_AZURE` (with
  `first_on_demand = 1`); GCP `PREEMPTIBLE_WITH_FALLBACK_GCP`, **to be validated in the pilot** (the legacy
  `use_preemptible_executors` value is also read). The cloud comes from the `availability` value itself.
- **Thresholds:** `C43.custo_minimo_usd` = 50, `C43.desconto_vm_spot` = 0.6, `C43.fracao_vm_workers` = 0.85,
  `C43.perda_preempcao` = 0.1.
- **Savings:** worker VM × discount × (1 − loss). Measured VM (`cloud_infra_cost` × worker share) or the
  adapter price × worker hours (or cluster hours × average workers). Medium confidence (low on GCP or
  without a VM price).
- **Fix:** step by step only; automatic in Phase 2 (medium risk, Photon pattern).
- **Cascade:** VM pot (`vm:<object>`), see item 9 of section 2.

### C44 · Over- or undersized warehouse (query history)

- **Detects:** from `query_history`, **undersized** warehouses (queue > 1 s on ≥ `frac_fila_alerta` of
  queries or spill on ≥ `frac_spill_alerta`) and **oversized** ones (Medium or larger, no queue, no spill
  and p95 ≤ `p95_curta_s`). Real-time is excluded. Complements C05.
- **Sources:** `query_history`, `warehouses`, `billing_usage` (`c44_warehouse_dimensionamento.sql`). Size
  comes as `X_SMALL`, `LARGE`, `2X_SMALL`: the SQL normalizes it.
- **Thresholds:** `C44.consultas_min` = 100, `C44.custo_minimo_usd` = 50, `C44.frac_fila_alerta` = 0.05,
  `C44.frac_spill_alerta` = 0.02, `C44.p95_curta_s` = 10, `C44.economia_degrau` = 0.5,
  `C44.premissa_conservadora` = 0.3.
- **Savings:** oversized: 30% of the cost (central; 50% ceiling one size down). Undersized: a performance
  finding with no savings (queue → `max_num_clusters`; spill → size).
- **Fix:** step by step only; "resize warehouse" in Phase 2 (medium risk).
- **Cascade:** after C40 and before C05, on `warehouse:<id>`.

### C45 · Consumed freshness (cadence vs. reads)

- **Question:** is the final table refreshed more often than users read it? Analyzes jobs and pipelines,
  follows lineage to the flow's final data, measures how often each consumer actually reads and suggests the
  cadence that serves the most demanding consumer without making anyone worse off. The **Freshness** tab shows
  the list and the diagram of the whole flow.
- **Sources:** `table_lineage` (`c45_linhagem.sql`: writes by jobs and pipelines in the scanned workspaces and
  reads of those tables from **any** workspace, including through views), `job_run_timeline`, `jobs`,
  `pipelines`, `job_task_run_timeline`, `node_timeline` and billing (`c45_produtores.sql`: producer cadence and
  cost, as in C06) and, optionally, `query_history` joined by `statement_id` (`c45_consultas.sql`: labels user
  reads coming from Power BI, Tableau etc. as "external BI").
- **Graph:** producer (`job:<id>`, `pipeline:<id>`) → table → reader. A job or pipeline that reads and writes is
  an intermediate node; one that only reads is a final consumer, like dashboards (`dashboard_id`), Genie spaces
  (`genie_space_id`), queries (`sql_query_id`), notebooks, alerts, apps and users (`created_by`).
- **Current cadence:** job: p50 of the interval between run starts; continuous when the trigger is `CONTINUOUS`
  or the job runs 20 h a day or more. Pipeline: continuous from `settings.continuous`; triggered pipelines and
  jobs without runs: p50 of the interval between writes in lineage.
- **Consumed cadence:** reads by the same consumer on the same table less than `sessao_min` minutes apart count
  as one (a dashboard fires several queries per refresh). Per consumer and table: p50 and p90 of the interval
  between distinct reads, days with reads, who read, the last 5 reads and the hourly histogram in the
  installation's `fuso_horario`.
- **Need heuristic:** consumer need = p50 of the interval between reads × `fator_necessidade`. With fewer than
  `leituras_min` reads in the period the consumer is **sporadic** and the assumed need is
  `necessidade_esporadica_min` (daily), with low confidence.
- **Propagation:** a table's need = minimum across its consumers; the need of a job that reads and writes =
  minimum across the tables it writes. So a node's need is that of the most demanding consumer across **every**
  path below it. A branch without consumers does not limit. The consumer that sets the minimum is the
  **binding consumer**, kept with the path to the producer. Beyond `profundidade_max` hops the reader counts as
  final (and confidence drops).
- **Suggestion:** the largest cadence in `cadencias_min` (5, 15, 30, 60 min, 2 h, 6 h, daily) that is ≤ the need
  and more spaced out than the current one × `folga_atual`; bursty producers must also reduce runs per day (the
  floor uses the day's average interval). Without such a cadence, or if it does not lower cost, the producer is
  **limited** (no finding; it shows in the tab).
- **Thresholds:** `C45.sessao_min` = 3, `leituras_min` = 5, `necessidade_esporadica_min` = 1440,
  `fator_necessidade` = 1.0, `folga_atual` = 1.2, `cadencias_min`, `profundidade_max` = 8, `nos_max` = 80
  (diagram only), `max_arestas` = 20000, `custo_minimo_usd` = 20, `minutos_execucao_continuo` = 10,
  `dias_minimos` = 7, `dias_sem_execucao_parado` = 7.
- **Left out of lineage:** internal tables (names starting with `__`, `event_log_*` and `__databricks_internal`
  catalogs), the same as C46; they filled the graph and used up the edge limit.
- **Stopped producer:** with no lineage writes or runs for `dias_sem_execucao_parado` days, counted from the most
  recent activity seen in lineage, the flow gets status "stopped" and is not a finding (job switched off during the
  window).
- **In the tab:** the binding consumer shows its reads on the flow's table (the node keeps its reads across every
  table); a table lists its writers even when they are outside the diagram and says how many readers lineage had
  before the edge limit; the CSV has one row per flow.
- **Savings:** the same logic as C06 on the C02-net base (direct + all-purpose × price ratio): cost per run × runs
  avoided, with the startup factor. Continuous streaming: cost per hour × hours avoided, with triggered/availableNow
  runs of `minutos_execucao_continuo` each.
- **Confidence:** high with a scheduled job (cron or periodic), every branch with a consumer and enough reads by
  the binding consumer; medium with a branch without consumers, a pipeline or continuous; low with a sporadic
  consumer, a truncated graph (`max_arestas` or depth), fewer than `dias_minimos` days of reads or no known
  consumer. **No known consumer:** low-confidence finding with no savings and no automation (C08 covers tables
  written and never read).
- **Fix:** `ajustar_cadencia` guide (job cron, streaming trigger with scheduled `availableNow`, or pipeline
  continuous → triggered, always checking with the consumer owners). Automatic action `ajustar_agendamento`
  (medium risk) only for jobs with a cron or periodic trigger.
- **Cascade:** "frequency" lever with C06, C07 and C22 on the same `job:<id>` or `pipeline:<id>` (the largest
  counts) plus the reconciliation in item 10 of section 2.

### C61 · Short jobs on all-purpose: startup outweighs the run

- **Detects:** jobs (`JOB_RUN` and `SUBMIT_RUN`) on a shared all-purpose cluster whose median task
  duration is shorter than a job cluster startup and that run often. Typical case: the cluster is shared
  on purpose because the job cluster took longer to start than to run.
- **Sources:** `job_run_timeline`, `job_task_run_timeline`, `clusters`, `node_timeline`, `jobs`,
  `table_lineage` and `billing_usage` (`c61_jobs_curtos_all_purpose.sql`).
- **Startup:** measured on the workspace job clusters = median of (first driver node in `node_timeline` −
  first task start). Run start and first task start are the same in the system tables (validated on 12/01:
  p50 = 0 s over 23k job-cluster runs); startup sits inside the task and shows up at the first node (p50
  3.3 min, p90 5.0 min over 51 job clusters in the demo workspace; 3.9 and 5.0 min account-wide). The
  measure is used with at least `C61.partida_amostras_min` job clusters and a positive value; otherwise
  `C61.partida_job_cluster_min` (6 min, editable in Admin).
- **Thresholds:** `C61.execucoes_min` = 20, `C61.execucoes_dia_min` = 24; median duration < startup.
- **Paths (period cost, same size and VM):** `current` = cluster (DBU + VM) × job task hours ÷ hours up;
  (a) **pool** = runs × (duration + `C61.partida_pool_min`) × (jobs DBU + VM) + VM of
  `C61.pool_instancias_ociosas` instance 24x7; (b) **serverless** = runs × duration × (jobs DBU + VM) ×
  `C61.serverless_fator` (range 0.8–1.3, center 1.0; no startup); (c) **job compute without a pool** =
  runs × (duration + startup) × (jobs DBU + VM), plus the startup wait on every run; (d) **right-sized
  all-purpose** = current (short auto-termination, consolidation into a multitask job, policy). DBU and
  VM paid during startup (assumption).
- **Decision rule (12/01):** serverless is the default when startup outweighs the run (always, in this
  check) or the job does not access the internal network. Pool or right-sized all-purpose (the cheaper
  one) only when the job **needs the internal network** and serverless has no NCC
  (`padroes.ncc_serverless` = false). Internal network, strongest signal first: installation name/tag
  (`padroes.regex_rede_privada`, `padroes.tag_rede_privada`; high confidence), lineage reads from paths
  outside Unity Catalog (medium), reads only from Unity Catalog tables = not needed (medium), no signal =
  not needed with low confidence (JDBC, Kafka and APIs do not show in lineage). The reason is in the finding.
- **Savings:** current − cost of the recommended path. **Confidence:** medium with measured startup and a
  network signal; otherwise low. **Effort:** medium (low for right-sized all-purpose).
- **Fix:** step-by-step only (`partida_jobs_curtos`), with the four paths; no automatic action.
- **C02:** the C02 savings of the same cluster drop by these jobs' share of task hours and the finding
  gets a caveat pointing to C61 (`checks6.conciliar_c61`). **Cascade:** right after C02, one finding per
  job, base = whole cluster (DBU + VM); jobs moving to serverless take their share of the cluster VM in C43.

## 5. Actions per check

| Check | Automatic action | Risk |
|---|---|---|
| C03 | `definir_auto_termination` | Low |
| C05 (high auto-stop) | `auto_stop_warehouse` | Low |
| C08 | `quarentena_tabela` | Low |
| C10 (resource) | `aplicar_tag` | Low |
| C12 (managed) | `predictive_optimization` | Low |
| C14 (level 1) | `pausar_job` | Low |
| C02 (live layer, per job) | `migrar_job_compute` | Medium |
| C16 | `ligar_photon` | Medium |
| C40 (warehouse with minimum > 1) | `min_clusters_warehouse` | Low |
| C41 (job) | `modo_performance_standard` | Medium |
| C45 (job with cron or periodic trigger, medium or high confidence) | `ajustar_agendamento`: changes only `schedule` (cron, keeping second and minute; daily one hour before the binding consumer's first read) or `trigger.periodic`, never beyond the needed cadence; bundle, Terraform, continuous, paused, `les_demo` and low-confidence locks; rollback to the value read in the dry-run | Medium |
| C01, C04, C06, C07, C09, C15, C19, C21, C22, C24 | None: step by step only | — |
| C18, C39, C42, C43, C44 | None: step by step only (C18 has cold starts; C43 and C44 are Phase 2) | — |
| C13, C25, C32, C33, C34, C35, C36, C38 | None: step by step only (C32 stops and restarts streams; C34 is Phase 2, "move job to serverless", medium risk; C33's duration health rule is a low-risk Phase 2 candidate) | — |
