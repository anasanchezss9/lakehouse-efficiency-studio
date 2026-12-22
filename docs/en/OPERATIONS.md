# Lakehouse Efficiency Studio operations

This guide covers daily use of the app, the admin tab, the audit trail, rotating the executor secret
and troubleshooting.

Related documents: [Installation](INSTALLATION.md), [Security](SECURITY.md) and [Rules](RULES.md).

## 1. Roles

Roles come from workspace groups and are checked on the server on every request (the UI only hides
buttons).

| Role | Group (default) | What it can do |
|---|---|---|
| User | `les-usuarios` | Analyze, view findings, generate explanations and guides, simulate (dry-run), confirm their own proposal, discard, roll back and export CSV |
| Approver | `les-aprovadores` | Everything a user can do, plus approve changes awaiting approval |
| Admin | `les-admins` | Everything an approver can do, plus the **Admin and health** tab (configuration adjustments and installation checks) |

Suggested routine: one analysis per week, review findings with object owners, handle the approval
queue the same day and check savings in billing after 30 days.

## 2. Running an analysis

At the top of the screen:

1. **Workspaces:** pick one, several or all. The picker marks the **hub** workspace and the workspaces
   where the **execution** identity is configured. In large accounts the list shows the first 200
   (hub, executor, then by name).
2. **Period:** 7 to 90 days (the default comes from `periodo_padrao_dias`).
3. **Source** (demo mode only): `Synthetic`, `Real` (the workspace's real system tables, read only) or
   `Mixed` (both side by side, with an origin badge). In production the source is always real.
4. Click **Analyze**. The analysis runs in the background and the result is stored in Delta
   (`<schema_app>.scans` and `<schema_app>.achados`); the latest analysis is reloaded when the app
   restarts.

If the hub workspace is in scope, the analysis also reads the current state of clusters, jobs,
warehouses and Unity Catalog objects through the API (live layer; see section 6).

**The workspace picker also filters the screen.** It is the scope of the next analysis and, at the same
time, the filter of every tab that depends on the source's latest analysis: Overview (KPIs, charts, matrix,
cascade and the C02 breakdown, recalculated from the findings and spend of the chosen workspaces only),
Findings, Tables and pipelines, Freshness, Compute, the CSV and "Export for review". With "All workspaces"
(or a selection covering every workspace of the analysis) the whole analysis shows; the header reads
"Showing 1 of 200 workspaces from the analysis of ...". Nothing reruns to filter.

- A chosen workspace that was not in the latest analysis: the screen shows "This workspace is not in the
  latest analysis" and the Analyze button instead of data from other workspaces. If only part of the
  selection was in the analysis, a notice says how many were left out.
- In Freshness the filter slices **producers** (jobs and pipelines that write, and their tables). The
  **consumers** of those tables still come from any workspace, as in the lineage, and the node shows
  "from <workspace>" when the consumer is in another workspace.
- Area- or account-level findings (C36, C12, C24, C25) stay in the workspace the check assigns them to
  (the area's main workspace or the hub).
- Analyses made before this version did not store spend by compute type per workspace: for their slices,
  spend by type and the all-purpose share have no value, with a notice to run again.
- The selection is saved per source in the browser. With nothing saved, the screen opens with the
  workspaces of the source's latest analysis.
- Architecture, Behind the scenes, Audit, Admin & health and App running cost do not change with the filter.

## 3. Overview

| Indicator | How it is computed |
|---|---|
| Monthly spend | List price in USD for the period, normalized to 30 days, with the contract discount and converted at the exchange rate |
| Potential savings / month | Sum of the **net** cascade savings, open findings only |
| Findings | Open findings; the subtitle shows how many have a fix in the catalog |
| Spend on all-purpose | Share of the period's spend on all-purpose SKUs |

The screen also shows spend by compute type and by workspace, savings by category, the **savings
cascade**, the status of each check (ok, no access, error) and the **next best actions**, sorted by
monthly savings divided by the effort weight (trivial 1, low 2, medium 4, high 8).

**Savings cascade:** findings on the same cost do not add up. The cascade groups findings by the
object that carries the cost, applies the levers in a fixed order (all-purpose to job compute,
auto-termination, pools, rightsizing, warehouses, quarantine, frequency, Photon, ...) and each lever
acts on what is left after the previous one. The table shows, per check, the "Summed" and "In
cascade" values, and how much would be double-counted. The full rule is in [Rules](RULES.md).

A check with "no access" does not stop the analysis: the other checks carry on and the Health tab
shows what is missing.

## 4. Findings list

Filters: search by object or title, category (cost, engineering, governance, performance), check,
workspace, origin (mixed source only), **Only with automatic apply** and **Show resolved**. The filter
bar sums the savings of the filtered open findings (simple sum, no cascade).

Each row shows:

- severity (high, medium, low, informational), check and category;
- **origin badge**: `Real` (real system tables), `Synthetic` (demo data) or `Real · live` (current
  state from the API, without waiting for the system tables);
- **status badge**: `Resolved` (the current state is already fixed) or `Resolved (simulated)` (the
  fix was simulated on an object that exists only in synthetic data);
- estimated monthly savings and confidence (high, medium, low);
- **How to fix**: `step by step` always; `automatic` when the action is available (with "simulated"
  if the object exists only in synthetic data); `automatic unavailable`, with the reason in the
  tooltip, when there is a catalog action but a guardrail blocks it.

## 5. Finding detail

### 5.1 Evidence and runs

The detail shows the summary, sample, effort, a link to the object and the **evidence** (the numbers
the rule used, with units). For job findings, **Recent job runs** lists the latest runs from the API,
with compute used, duration, startup and cost: measured from billing once it arrives, or estimated
(0.25 DBU/h per vCPU times list price; with Photon, multiplied by the cloud factor).

### 5.2 AI explanation

**Explain with AI** produces a short explanation, up to three risks, up to three items to validate
with the business, the suggested action and a confidence level. The AI receives only the finding's
metadata and metrics, never data rows. The applicable action is always the catalog action set by the
rule: the UI shows whether the AI suggestion matches it. If the LLM fails, the rest of the app keeps
working.

### 5.3 Step by step

**Step by step** generates a guide from a versioned template per action type (in
`app/guides/<language>/`), filled in with the finding data. The LLM writes only the prose parts (why
fix it, impact, notes); commands, SQL and code snippets come from the template. Without the LLM, the
guide comes from the template only. The guide can be copied, and **Mark as done** records the intent
in the audit trail; the next scan confirms whether it was resolved. Generating a guide changes nothing.

### 5.4 Apply automatically

Available only when the action is in the catalog, automatic mode is on (globally and for the action),
the finding passes the guardrails and, in production, the executor is configured for the object's
workspace. The flow has six stages, shown on screen:

1. **Dry-run:** enter the parameters if any (auto-termination or auto-stop minutes, tag value,
   acknowledgment of a job's dependencies) and click **Simulate (dry-run)**. The app reads the current
   state with the read identity and shows the field-by-field before and after, the impact, whether the
   cluster will restart and how to roll back. Nothing changes. If a guardrail blocks it, the proposal
   is "blocked by the guardrails" with the reason.
2. **Review:** the requester confirms. If `exigir_numero_mudanca` is on, enter the change number. If
   the cluster is running and will restart, tick the restart acknowledgment.
3. **Approval:** for risk levels in `aprovacao_obrigatoria_riscos` or `duas_pessoas_riscos`, the
   proposal stays "awaiting approval" until someone in the approvers group clicks **Approve and
   apply**. Under the two-person rule, the approver must differ from the requester. For other risk
   levels, the requester's confirmation runs the change.
4. **Execution:** the app writes the approval to the audit trail, re-reads the state, re-checks the
   guardrails (including the demo lock), refuses if the state changed since the dry-run, applies a
   single command with the executor SP, re-reads the object and verifies the new state.
5. **Audit:** each stage becomes an event with requester, approver, executor, before and after, result
   and the user agent carrying the `change_id`.
6. **Rollback:** on an "applied" change, **Roll back** re-applies the saved previous state through the
   same path, after re-reading the object and checking the demo lock.

Possible change states: proposed, blocked by the guardrails, awaiting approval, applied, failed,
rolled back and discarded. A proposal can be discarded before execution.

For **Pause the job schedule**, the app also generates the **notice to the owner**, a ready-to-send
text. Sending is not automatic.

### 5.5 History

**Finding history** lists everything done on the finding: guides generated, proposals, approvals,
executions and rollbacks.

## 6. "Resolved" and billing lag

Billing system tables arrive a few hours late. To avoid waiting, configuration checks verify the
current state through the hub workspace API on every new analysis:

| Check | Considered resolved when |
|---|---|
| C02 | No job task uses `existing_cluster_id` |
| C03 | Auto-termination between 1 min and `C03.limite_padrao_min` |
| C05 | Auto-stop between 1 min and `C05.auto_stop_max` |
| C08 | The table has the `les_quarentena` tag or its comment starts with `[QUARENTENA` |
| C12 | `enable_predictive_optimization = ENABLE` on the schema |
| C14 | The job schedule is `PAUSED` |
| C16 | Every job cluster uses `runtime_engine = PHOTON` |

Configuration findings from the previous analysis that were not detected again are also checked, if
the object still exists. A resolved finding stays in the list with the `Resolved` badge and is excluded
from potential savings. The cost effect shows up in billing only hours later. The live layer sees only
the hub workspace and only the objects the read identity is allowed to see.

## 7. Tables and pipelines

This tab shows, from lineage, the tables with writes, the most and least read, those written and not
read in 90 days, and those updated far more often than they are read, with the producer (job,
pipeline or notebook), the attributed cost and the 30- and 60-minute simulation. Data cost is the
producer cost divided by the tables it writes (simple allocation). Lineage does not see direct reads
from storage.

### Freshness

The **Freshness** tab (C45) answers whether final tables are refreshed more often than users read them.
On the left is the list of producers (job or pipeline) with current cadence → suggestion, status, savings,
confidence and binding consumer, with status, workspace and confidence filters. On the right, visible as soon
as the tab opens and with the first flow selected, is the lineage map in the same design as the domain map:
columns by layer (raw/bronze, silver, gold facts and metrics, gold dimensions, final consumers, from the schema
layer or the position in the graph), table cards with the writing job or pipeline as a chip ("⚙ job · 5 min"),
consumers in dark cards with their type and "reads every X", and curves colored by status (green = can space
out, orange = limited, dashed red = path to the binding consumer, gray = ok or no consumer). **By producer**
shows the whole flow around the producer: everything it reads, every table that depends on it and the other
branches leaving the same tables. **Full map** shows every flow in a workspace, with search, zoom (Ctrl/⌘ +
wheel or buttons) and pan. Hovering or keyboard-focusing a node highlights everything upstream and downstream;
clicking (or Enter) opens the card with who writes, the p50/p90 interval between reads, last reads, access
hours (in the installation's `fuso_horario`) and who read. On the real source, dashboards and Genie spaces show
their names when the app SP can read them through the hub workspace API; otherwise, type and id. **Open
finding** leads to the step-by-step guide or the **Adjust schedule** action (medium risk, with approval).
Before changing anything, check with the consumer owners, including reads outside Unity Catalog, which lineage
does not see.

## 8. Audit and export

The **Audit** tab shows the most recent events, with an **Automatic mode only** filter. Recorded
events: `scan`, `dry_run`, `enviada_para_aprovacao`, `aprovada`, `aplicada`, `bloqueada`, `falhou`,
`reversao_solicitada`, `revertida`, `reversao_falhou`, `rejeitada`, `guia_gerado`,
`marcado_como_feito`, `marcado_resolvido`, `reaberto`, `config_alterada`, `pacote_exportado`, `pacote_mapa_baixado`,
`pacote_importado` and `pacote_removido`. The "Already resolved" mark is also stored in the app schema's `resolucoes` table
(append-only; the latest row of each finding wins).

The **CSV** button at the top exports the findings of the latest analysis (check, category, severity,
workspace, object, title, monthly savings, confidence, effort, action and link).

To export the full audit trail, query the Delta table:

```sql
SELECT ts, evento, change_id, finding_id, modo, pessoa_email, executor, detalhes
FROM <catalog>.<schema_app>.auditoria
ORDER BY ts DESC;
```

The `<catalog>.<schema_app>.mudancas` table keeps one row per transition of each change (append-only).
To link a change to the Databricks audit log, see [Security](SECURITY.md).

### 8.1 Export for review (package for a Databricks specialist)

The **Export for review** button, next to CSV, builds a ZIP with the on-screen analysis results to send to a Databricks
specialist, who reviews whether the recommendations make sense. The dialog shows the analysis (date, source, number of
findings and workspaces), **Anonymize** (default: yes) and the report language, with what is and is not included.

| File | Content |
|---|---|
| `manifesto.json` | App version (version and code SHA-256), when and who exported, source, period, workspaces (count and purpose), cloud and region, currency, exchange rate, discount used (and where it came from), thresholds and the relevant configuration. No secrets, tokens, service principal IDs, warehouse, endpoint, URLs, app catalog/schemas or groups |
| `achados.json`, `achados.csv` | Every finding: check, title, summary, object, workspace, purpose, area, gross and net savings (cascade), effort, confidence, matrix quadrant, status, recommendation, suggested action with parameters, evidence and `extra` |
| `resumo.json` | Overview, cascade, matrix, status of each check (ok/error/partial, duration, notices such as partial timeout), freshness (flows, nodes and edges), compute inventory, table usage and the C02 breakdown |
| `catalogo_tecnico.json` | The SQL and rules of each check (same as **Under the hood**), without the installation components |
| `relatorio.html` | Self-contained report in the chosen language: KPIs, matrix, top findings by net savings, assumptions and check status |
| `LEIAME.txt` | What each file is and how to open the package in the app |

**Anonymization (on by default).** Names and IDs of workspaces, jobs, clusters, warehouses, pipelines, endpoints,
policies, catalogs, schemas, tables, emails and people become stable pseudonyms within the package (`ws-1a2b3c4d`,
`job-…`, `tb-…`; HMAC-SHA-256 with a random salt per export, so two exports give different pseudonyms). A workspace's id
and name get the same pseudonym. Structured fields go first, by key name; then every text (titles, summaries, SQL, graph
nodes, dictionary keys) replaces the known identifiers (identifier-bounded; numbers under 6 digits and words up to 3
letters stay, so costs and sentences are not mangled), and remaining emails, URLs and UUIDs become pseudonyms or
`<url>`. Workspace links and URLs are dropped. Costs, counts, node types, runtime, SKUs, thresholds and the chargeback
area are kept. The pseudonym → original mapping is **not in the ZIP**: it stays in server memory for 24 h and whoever
exported (or an admin) downloads it with **Download the mapping** (`GET /api/export/mapa/<export_id>`). Without
anonymization the original names go, but never secrets, SP IDs or URLs.

Every export is audited (`pacote_exportado`: who, when, analysis, source, anonymized or not, language, size), and so is
every mapping download (`pacote_mapa_baixado`). API: `GET /api/export/pacote?fonte=&scan_id=&anonimizar=true|false&lang=`.

### 8.2 Importing a package (Databricks side)

In **Admin & health → Import analysis package**, an admin uploads an exported ZIP (up to 50 MB; package format and
version are checked; `POST /api/import/pacote`). The analysis shows up under the **Imported** source, with a badge and a
banner saying when, by whom and from which source it was exported: every tab works with the package data (overview,
findings, tables, freshness, compute, under the hood), but it is read-only: no new analysis, no dry-run, apply or "mark
as done", no live runs and no app cost. The package lives only in memory until the app restarts or until **Remove**
(`DELETE /api/import/pacote`); import and removal are audited.

## 9. Admin and health

This tab is visible only to the admins group.

### 9.1 Configuration adjustments

Changes take effect immediately, without a redeploy. Each adjustment requires a reason, is recorded
in the audit trail (`config_alterada`) and stored in `<schema_controle>.configuracao` with the previous
value, new value, version, who changed it, when and why. The table is append-only; the latest version
of each key wins. At startup the app re-applies the adjustments; those no longer valid are listed under
"Adjustments ignored at startup".

| Key | Accepted values |
|---|---|
| `modo_automatico.global` | `ligado` (on) or `desligado` (off) |
| `modo_automatico.por_acao.<action>` | `ligado` or `desligado`, for each action listed at install time |
| `aprovacao.aprovacao_obrigatoria_riscos` | List of `baixo`, `medio`, `alto`; must contain `medio` and `alto` |
| `aprovacao.duas_pessoas_riscos` | List of `baixo`, `medio`, `alto`; must contain `medio` and `alto` |
| `aprovacao.exigir_numero_mudanca` | `true` or `false` |
| `cambio` | 0.01 to 1000 |
| `desconto` | 0 to 0.9 |
| `limiares.<check>.<key>` | Any numeric threshold in `thresholds.yaml`, from 0 to the larger of 1000 or 100 times the current value |

Not changeable here (install time or code only): the mode (demo or production), the default source,
identities and groups, catalog and schemas, the warehouse, the LLM endpoint, the currency, non-numeric
thresholds (regexes and lists) and the demo `les_demo=true` lock. Adjusted thresholds apply from the
next analysis.

### 9.2 Installation health

**Run check** verifies:

- each source in the view layer: it exists, has the columns the rules use and is not empty (in demo,
  split into synthetic and real sources);
- the reader SP's direct access to system tables (informational: shows the grants that would be
  needed without the view layer);
- configuration reads through the API (clusters and jobs visible in the hub);
- the language model;
- MLflow Tracing (active, experiment and error);
- the executor SP token in each workspace in `executor.workspaces` (it only issues the token and calls
  no API);
- writes to the control schema (creates the `saude_teste` table, writes and deletes a row);
- Delta persistence, version and mode.

## 10. Rotating the executor secret

The executor SP's OAuth secret is short-lived (30 days by default). Before it expires:

```bash
python install/executor.py --profile <profile> --rotacionar [--dias-segredo 30]
python install/executor.py --profile <profile> --validar
databricks bundle run lakehouse_efficiency_studio -t <target> -p <profile>
```

The first command generates a new secret and replaces the value in the secret scope. The second issues
a token with the stored secret and checks that the SP is not an admin. The third restarts the app so it
reads the new value. Afterwards, revoke the SP's old secrets. If the secret expires, the Health tab
shows the token error and automatic executions fail; analysis and step-by-step guides keep working.

## 11. Demo data

In demo mode, the `les-demo-regenerar-sintetico` job regenerates the synthetic data every day at 05:30
(America/Sao_Paulo). To refresh right away, run `python demo/gerar_sintetico.py --profile <profile>`.
The real demo job fails on purpose every 6 hours; pause it in Jobs when the demo is idle.

## 12. Troubleshooting

| Symptom | Likely cause and what to do |
|---|---|
| "Acesso restrito ao grupo ..." (403) | The person is not in the required group. Add them and reload |
| Empty workspace list or load error | The `workspaces_latest` view cannot read `system.access.workspaces_latest`. Check the `access` system schema and the view owner's grant |
| Check shows "no access" | The source is missing, a column is missing or a grant is missing. The Health tab shows the source and missing columns |
| Delta persistence error in Health | The app SP lacks grants on the app and control schemas. Run `prereqs.py --pos-deploy` |
| AI explanation fails | Endpoint unavailable or missing `CAN_QUERY`. The guide comes from the template only |
| "automatic unavailable" | Check the tooltip: action turned off by the admin, guardrail (bundle, Terraform, `SUBMIT_RUN`, no schedule), executor not configured for the workspace or, in demo, a real object without `les_demo=true` |
| Dry-run "blocked by the guardrails" | Re-reading the state hit a guardrail. Fix it step by step or in code |
| "The object state changed since the dry-run" | Someone changed the object between dry-run and execution. Create a new dry-run |
| "Só quem pediu confirma a proposta" (only the requester confirms) | Someone else tried to confirm. They should approve through the approval flow |
| "Regra de duas pessoas" (two-person rule) | The requester tried to approve. Another member of the approvers group must approve |
| Execution "failed" with 401 or 403 | Expired executor secret or SP without `CAN_MANAGE` on the object. Run `executor.py --validar` and check permissions |
| Fixed finding not shown as Resolved | The hub was not in the analysis scope or the read identity cannot see the object |
| Savings not visible after the fix | Billing arrives hours late. Compare again after one or two days |
| MLflow Tracing off | `LES_MLFLOW_EXPERIMENT_ID` not set or the app SP lacks `CAN_EDIT` |
| Stale demo data | The regeneration job is paused or failed. Run the generator manually |
