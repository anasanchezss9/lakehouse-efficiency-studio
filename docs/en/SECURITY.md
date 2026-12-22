# Lakehouse Efficiency Studio security

This document describes the identities, permissions, what the product can change, the guardrails,
the audit trail, rollback and how the AI handles data. It is meant as the basis for information
security and change management reviews.

Related documents: [Installation](INSTALLATION.md), [Operations](OPERATIONS.md) and [Rules](RULES.md).

## 1. Principles

- **Everything runs in the customer's account.** The app, the warehouse, the LLM (the workspace's
  Foundation Model API endpoint) and the tables live in the hub workspace. Nothing is sent to
  Databricks or to third parties.
- **Read and write are separate.** One identity reads and never changes anything; another only changes
  things after a recorded approval.
- **Closed catalog.** Automatic mode only runs known actions, implemented in code, with dry-run,
  verification and rollback. The LLM never executes anything.
- **Audit before writing.** If writing the audit record fails, the write does not happen.
- **Degrades without breaking.** Without the LLM, a source or the executor, the rest keeps working.

## 2. Identities

| Identity | Used for | Does not |
|---|---|---|
| Person (app user) | Opening the app, choosing the mode, requesting, confirming, approving and rolling back. The Databricks Apps headers identify them; their identity token is used only to read their own groups (SCIM `Me`) | Read data or execute anything; needs no access to system tables |
| Reader SP (the app's service principal, credential managed by Databricks Apps) | Reading the source views, reading object state for the dry-run and the live layer, calling the LLM, writing snapshots, proposals, audit and adjustments | Hold any write permission outside the app and control schemas |
| Executor SP (`sp-les-executor`, separate and not an admin) | Applying and rolling back only approved catalog changes, on the hosts in `executor.workspaces` | Read system tables; it is not used by analysis or step-by-step guides |
| Installer | Running the installation scripts and the deploy | Get used by the app at runtime |

App roles (user, approver, admin) come from the configured groups and are decided on the server on
every request. Identity headers are trusted only when the app runs inside Databricks Apps. The app
declares no user data scopes (`user_api_scopes`); it uses only the default identity scopes.

## 3. Least-privilege grants

| Principal | Grants |
|---|---|
| Reader SP | `USE CATALOG` on the app catalog; `USE SCHEMA` and `SELECT` on the source schema; `USE SCHEMA`, `SELECT`, `MODIFY` and `CREATE TABLE` on the app and control schemas; `CAN_USE` on the warehouse; `CAN_QUERY` on the LLM endpoint; `READ` on the executor secret; `CAN_EDIT` on the MLflow experiment (optional); the lowest read level on analyzed objects (`CAN_VIEW` on jobs and warehouses, `CAN_ATTACH_TO` on clusters, `SELECT` or `BROWSE` on target tables and schemas) |
| Executor SP | Regular user in each selected workspace; `CAN_MANAGE` only on approved clusters, jobs and warehouses; `SELECT`, `MODIFY` and `APPLY TAG` on quarantine target tables; `MANAGE` on predictive optimization target schemas; `CAN_USE` on the app warehouse (for the actions' SQL). Never an admin |
| Users group | `CAN_USE` on the app. No data grants |
| Admins group | `CAN_MANAGE` on the app |
| Source view owner (installer) | `USE SCHEMA` and `SELECT` on the system schemas read |

**Be careful with the source views.** In Unity Catalog a view reads with its owner's privileges.
Anyone with `SELECT` on a source view reads the matching system table without any grant on
`system.*`. Therefore:

- only the reader SP gets `SELECT` on the source schema;
- the installation permissions report flags `SELECT` for any other principal (direct or inherited)
  and broad grants (`users`, `account users`, `all users`), and installation stops with exit code 2
  for direct cases;
- a dedicated catalog without broad grants is recommended;
- in demo, the views over the real system tables filter rows on `current_user()`, returning data only
  to the installer and the reader SP.

The installer also refuses to make the app accessible to `users` or `account users`.

## 4. Closed action catalog

Every finding has the **step by step** mode, which only produces text. The **apply automatically**
mode exists only for the actions below.

| Action | Object | Risk | How it applies (executor SP) | Rollback |
|---|---|---|---|---|
| `definir_auto_termination` | All-purpose cluster | Low | `clusters/update` on `autotermination_minutes` only (10 to 240 min) | Previous value |
| `auto_stop_warehouse` | SQL warehouse | Low | `sql/warehouses/{id}/edit` with the new `auto_stop_mins` (5 to 120 on serverless, 10 to 120 on classic) | Previous value |
| `aplicar_tag` | Job or cluster | Low | Chargeback tag with a value from the allowed list | Previous tags (`jobs/reset` for jobs) |
| `quarentena_tabela` | Table | Low | Tag `les_quarentena=<date>` and comment `[QUARENTENA ...]`; does not revoke access, delete or stop the producer | `UNSET TAGS` and previous comment |
| `predictive_optimization` | Schema | Low | `enable_predictive_optimization = ENABLE` | Previous value (`INHERIT`, `DISABLE`) |
| `pausar_job` | Job | Low | `pause_status = PAUSED` on the schedule, tag `les-pausado=<date>` and a line in the description | Previous schedule, tags and description (`jobs/reset`) |
| `migrar_job_compute` | Job | Medium | `jobs/reset`: each task swaps the all-purpose cluster for a job cluster with an equivalent spec, with libraries copied | Full previous settings (`jobs/reset`) |
| `ligar_photon` | Job | Medium | `jobs/reset` with `runtime_engine = PHOTON` on the job clusters | Full previous settings (`jobs/reset`) |

**Risk levels:**

- **Low:** the requester's confirmation is enough, unless the configuration requires approval.
- **Medium:** mandatory approval by a member of the approvers group before execution (configuration
  default).
- **High:** no high-risk action is in the catalog. Such findings are step by step only. The
  configuration always keeps `alto` (high) in both the mandatory approval and two-person lists.

What the app never does: delete tables, data or files; run `DROP`, `DELETE`, `TRUNCATE` or `VACUUM`;
change data access permissions; change notebook, DAG, bundle or Terraform code; change resources
managed as code; apply anything without human confirmation.

## 5. Safety guardrails

The engine checks, in this order:

1. **Catalog and configuration:** the action exists, is implemented, is not high risk, and automatic
   mode is on (globally and for the action).
2. **Static guardrails on the finding**, computed by the rule:
   - job managed by an Asset Bundle (`deployment.kind = BUNDLE`) or resource with a Terraform tag: the
     next deployment would undo the change, so it is step by step only, with the change made in code;
   - `SUBMIT_RUN` runs from an external orchestrator: the fix belongs in the DAG code;
   - a job failing 100% with no Databricks schedule: there is nothing to pause.
3. **Executor configured** for the object's host (in production). In demo, objects outside the hub or
   without an executor become simulated executions.
4. **Demo lock** (section 6).
5. **Current-state guardrails**, read by the reader SP during the dry-run: cluster that is not
   all-purpose, schedule already paused, recent success, `run_job` dependencies not acknowledged, table
   already quarantined, schema with predictive optimization already on, node type without Photon
   support, job without classic job compute, among others.
6. **Human approval** recorded in the audit trail before any write call.
7. **Re-read before executing:** the state is read again; the demo and state guardrails are re-applied;
   if the state changed since the dry-run, execution is refused.
8. **Verification after executing:** the object is re-read and, if the new state is not confirmed, the
   change is marked "failed".

Parameters are validated by the engine (minute ranges, tag value within the allowed list, strictly
formatted table and schema names).

## 6. Demo mode lock

In demo mode the app only changes real resources tagged `les_demo=true`, which the demo itself created.
The lock:

- is checked at dry-run and **checked again right before execution**, with the state re-read by the
  reader SP, and also before a rollback;
- blocks real findings (real or mixed source) on objects without the tag, which stay step by step
  only;
- is not configurable: there is no configuration key or Admin tab setting to turn it off;
- is backed by permissions: in demo, the executor SP has `CAN_MANAGE` only on demo resources.

Objects that exist only in synthetic data receive no write call: the execution is recorded as
simulated.

## 7. Audit

- Every change transition (dry-run, sent for approval, approval, execution, block, failure, rollback,
  discard) and every configuration adjustment becomes an event in `<schema_app>.auditoria`, with the
  person (email and ID), executor, mode, `change_id` and details (before, after, result).
- The approval event is written **before** any write. If writing it fails, execution does not happen.
  The same applies to admin adjustments.
- `<schema_app>.mudancas` is append-only: one row per transition of each change.
- Every executor SP call carries the user agent `lakehouse-efficiency-studio/<version> change_id=<id>`.
  In the Databricks audit log the action appears under the executor SP, and the `change_id` links the
  event to the person who requested it and the one who approved it:

```sql
SELECT event_time, action_name, user_identity.email, user_agent, request_params
FROM system.access.audit
WHERE user_agent LIKE '%lakehouse-efficiency-studio%change_id=%'
ORDER BY event_time DESC;
```

We recommend an alert on any executor SP action without a `change_id` in the user agent.

## 8. Rollback

The previous state of the changed fields is saved with the change. **Roll back** re-reads the object,
checks the demo lock and re-applies the previous state through the executor SP. For job actions that
use `jobs/reset`, the previous settings are restored in full. Rollback is audited too
(`reversao_solicitada`, `revertida` or `reversao_falhou`).

## 9. AI and data

**What the LLM receives:** the check, category, title, summary, object type, ID and name, workspace
name, the evidence (metrics and settings such as hours, counts, costs and minutes), estimated savings,
confidence, the action suggested by the rule and the guardrails. It never receives rows from business
tables.

**What the LLM cannot do:** call APIs, run SQL or pick an action outside the catalog. The response is
validated: an unknown action becomes "none", texts are truncated and the applicable action remains the
rule's. In guides, the LLM writes prose only; commands, SQL and code come from versioned templates.

**Where data stays:** the LLM is the workspace's own Foundation Model API endpoint, called by the reader
SP. Snapshots, proposals and audit live in Delta in the app catalog.

**MLflow Tracing (optional):** with `LES_MLFLOW_EXPERIMENT_ID` set, explanation and guide calls become
traces in a workspace experiment where only the app SP has `CAN_EDIT`. Traces keep the prompt (the
metadata above) and the response, with check, action and language tags.

## 10. Admin configuration limits

The admins group can, without a redeploy, turn automatic mode and each action on or off, change the
approval lists, require a change number and adjust the exchange rate, discount and numeric thresholds.
Limits:

- `alto` (high) cannot be removed from `aprovacao_obrigatoria_riscos` or `duas_pessoas_riscos`, and `medio`
  (medium) cannot be removed from `aprovacao_obrigatoria_riscos`;
- discount up to 0.9 and exchange rate between 0.01 and 1000;
- mode, identities, groups, catalog, schemas, warehouse, LLM endpoint and the demo lock cannot be
  changed on the Admin tab;
- each adjustment requires a reason and is recorded (who, when, why, previous value).

Production recommendation: keep `medio` (medium) in both lists (approval and two people).

## 11. Executor secret

The executor SP uses a short-lived OAuth (client credentials) secret, stored in a secret scope and
delivered to the app as a resource with `READ`. `executor.py` fails if the SP is in the `admins`
group. Rotate the secret before it expires (see [Operations](OPERATIONS.md)) and revoke old ones. If
available, restrict network access (IP access lists or equivalent controls). To turn automatic mode
off, set `modo_automatico.global: desligado` or remove the SP from the workspaces: analysis and
step-by-step guides keep working.

## 12. Shared workspaces

In a workspace used by other teams (such as a demo instance):

- use `modo: demo`, which enables the `les_demo=true` lock;
- give the executor SP `CAN_MANAGE` only on demo resources, as `executor.py` does in demo;
- give the reader SP the lowest read level (`CAN_ATTACH_TO` on the cluster, `CAN_VIEW` on the demo job
  and warehouse);
- use real views with identity filtering (`schema_fontes_real`) if you want to show real data;
- restrict the app to the users group and avoid broad grants on the catalog;
- pause the demo job that fails on purpose when the demo is not in use.

Other controls: the app sends `X-Content-Type-Options: nosniff`, `Referrer-Policy: same-origin` and
`Cache-Control: no-store` on API responses, and the public configuration shown in the UI contains no
secrets.
