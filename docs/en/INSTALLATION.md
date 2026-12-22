# Lakehouse Efficiency Studio installation

This guide explains how to install Lakehouse Efficiency Studio in a Databricks workspace (the "hub
workspace"), in production or demo mode. Installation takes about one hour when the required
permissions are already in place; machine time is ~15 min (from-scratch rehearsal on 11/30/2026: `prereqs` 1 min
53 s, deploy 30 s, `--pos-deploy` 1 min 18 s, `bundle run` 2 min 49 s, Health 2 min 17 s and the first
single-workspace analysis 5 min 30 s, with C25).

Related documents: [Operations](OPERATIONS.md), [Security](SECURITY.md) and [Rules](RULES.md).

## 1. What gets installed

| Component | Where | Created by |
|---|---|---|
| Databricks App `lakehouse-efficiency-studio` (FastAPI + React) | Hub workspace | `databricks bundle deploy` |
| App schema (`schema_app`): snapshots, findings, changes and audit | `<catalog>` | `install/prereqs.py`; the tables are created by the app at startup |
| Control schema (`schema_controle`): schema version and admin adjustments | `<catalog>` | `install/prereqs.py`; tables created by the app |
| Source schema (`schema_fontes`): views over `system.*` (production) or over synthetic data (demo) | `<catalog>` | `install/prereqs.py` |
| Groups `les-usuarios`, `les-aprovadores`, `les-admins` (configurable names) | Hub workspace | `install/prereqs.py` |
| Executor secret scope | Hub workspace | `install/prereqs.py` or `install/executor.py` |
| Executor SP `sp-les-executor` (optional) | Hub workspace and selected remote workspaces | `install/executor.py` |
| MLflow experiment for AI traces (optional) | Hub workspace | `install/prereqs.py` (`--pos-deploy` gives the app SP `CAN_EDIT`) |
| Daily synthetic data regeneration job | Hub workspace, **demo only** | `databricks bundle deploy -t demo` |

The app always reads system tables through the view layer, using the app's own identity (the "reader
SP"). Automatic fixes, when enabled, are performed by a second service principal (the "executor SP")
that is not an administrator. Details in [Security](SECURITY.md).

## 2. Prerequisites

### 2.1 Tools on the installer's machine

- Databricks CLI with a profile pointing to the hub workspace (`<profile>`).
- Python 3.11 with `databricks-sdk`, `pyyaml` and `requests`.
- A copy of this repository. The installation scripts run locally and use the CLI profile.

### 2.2 Roles and who grants what

| Who | What they must do or grant |
|---|---|
| Metastore admin | Enable the `billing`, `compute`, `lakeflow`, `access`, `query`, `storage` and `serving` system schemas (optional: without it, C18 and C40 run on billing only), and grant `USE SCHEMA` and `SELECT` on them to the installer (who will own the source views) |
| Hub workspace admin | Run `prereqs.py` and `executor.py`: create groups, the secret scope and the executor SP; generate the SP's OAuth secret; set app permissions; confirm that Databricks Apps and the app identity scopes (`iam.current-user:read`, `iam.access-control:read`) are allowed in the workspace |
| Owner of `<catalog>` (or someone with `CREATE SCHEMA` and the right to grant on it) | Create the product schemas and grant the minimum privileges to the app SP and the executor SP |
| SQL warehouse owner | Give the installer `CAN_MANAGE` (the bundle grants `CAN_USE` to the app; `executor.py` grants `CAN_USE` to the executor SP) |
| Account admin | Only if the executor SP will act in remote workspaces: add the same SP, as a regular user, to each selected workspace |
| Owners of the objects automatic mode may change | Grant `CAN_MANAGE` to the executor SP only on the clusters, jobs and warehouses approved by change management |

In practice the installer is usually a hub workspace admin who also owns the app catalog. The
installer identity is not used by the app at runtime.

### 2.3 Workspace resources

- **SQL warehouse** (serverless recommended). All queries from the app and the scripts run on it.
- **Foundation Model API endpoint** (default `databricks-claude-sonnet-5-5`). Without it the app works
  without AI explanations and guides come from the template only.
- **Databricks Apps** available in the hub workspace region.

### 2.4 Recommendation: a dedicated catalog without broad grants

Install the product in a dedicated catalog with no `SELECT`, `USE CATALOG` or `ALL PRIVILEGES` for
`users`, `account users` or other broad groups.

The reason: in Unity Catalog a view reads with its owner's privileges. The source views are
`SELECT * FROM system.<schema>.<table>` and are owned by the installer. Anyone with `SELECT` on one of
these views reads the content of the matching system table (cost, configuration and audit for every
workspace in the region) without any grant on `system.*`. That is why the product grants `SELECT` on
the views only to the app SP, and the permissions report flags any grant inherited from the catalog
or the metastore.

## 3. Configuration

Edit `config/lakehouse-efficiency-studio.yaml` before running the scripts. `prereqs.py` validates the
file and writes `app/les_config.yaml`, which the app reads at startup. Do not edit
`app/les_config.yaml` by hand.

| Key group | Purpose |
|---|---|
| `versao_config` | File format version |
| `modo`, `preset_demo`, `fonte_dados` | `producao` (views over `system.*`) or `demo` (views over synthetic data). In `demo`, `preset_demo` picks the scenario in `demo/presets/` and `fonte_dados` sets the default source: `sintetico`, `real` or `misto` (mixed). In production the source is always `real` |
| `organizacao.nome`, `organizacao.logo` | Name shown in the header and in AI texts; optional logo |
| `cloud`, `regiao` | `gcp`, `aws` or `azure`; selects the cloud adapter (Photon DBU factor and reference VM prices) |
| `idioma_padrao`, `tema` | `pt-BR` or `en`; `neutro` or `databricks` |
| `moeda`, `cambio`, `desconto` | Display currency, currency units per 1 USD and overall contract discount (0 to 1). List prices are in USD |
| `catalogo_app`, `schema_app`, `schema_controle`, `schema_fontes` | Product catalog and schemas. In demo also `schema_sintetico` and, for real or mixed source, `schema_fontes_real` |
| `restringir_fontes` | Production only, and only when the catalog inherits broad grants (no dedicated catalog): source views filter by `current_user()` and return rows only to the installer and the app SP. Default `false` |
| `app_nome` | Databricks App name; same as the bundle's `app_name` variable (`--var app_name=` or `BUNDLE_VAR_app_name`). Another instance in the same workspace uses another name |
| `mlflow_experimento_id` | AI traces experiment, written by `prereqs.py` (empty turns tracing off) |
| `warehouse_id`, `workspace_hub`, `llm_endpoint` | Query warehouse, hub workspace host and LLM endpoint |
| `tag_chargeback.chave`, `tag_chargeback.valores` | Cost-center tag checked by C10 and the values accepted by the "apply tag" action |
| `orquestrador_externo.nome`, `regex_run_name` | Display name of the external orchestrator (e.g. Airflow) and the regex that strips dates and suffixes from the `run_name` of `SUBMIT_RUN` runs |
| `fontes_streaming` | Labels used in the guides (e.g. Kafka) |
| `padroes.regex_sandbox` | Exploration/sandbox catalogs (C09); empty disables it |
| `padroes.regex_safra` | Table name with a date ("snapshot", C09) |
| `padroes.regex_camada_ingestao` | Entry-layer tables (C35), default `raw`/`bronze` |
| `padroes.regex_rede_privada`, `padroes.tag_rede_privada` | Jobs that need private networking without serverless connectivity (C34): name or tag |
| `padroes.regex_policy_jobs` | Self-service workflows policy (C02 cut) |
| `orcamentos` | Monthly budget per area (chargeback tag value), in the installation currency (C36); editable in Admin |
| `limiares` | This installation's thresholds on top of `app/rules/thresholds.yaml` (e.g. `C14.falhas_consecutivas: 3`, C35 Kafka and Debezium costs) |
| `checks_desligados` | Checks that do not run per origin (`sintetico`, `real`), e.g. `real: [C25]` |
| `grupos.usuarios`, `grupos.aprovadores`, `grupos.admins` | Workspace groups that map to the user, approver and admin roles |
| `executor.*` | Executor SP name, `client_id` (filled in by `executor.py`), secret scope and key, and the list of hosts where the executor may act |
| `modo_automatico.global`, `modo_automatico.por_acao.*` | Turns automatic mode on or off as a whole and per catalog action |
| `aprovacao.aprovacao_obrigatoria_riscos`, `duas_pessoas_riscos`, `exigir_numero_mudanca` | Which risk levels require explicit approval, which require two people, and whether a change number is mandatory. Production recommendation: `[medio, alto]` in both lists |
| `periodo_padrao_dias` | Default analysis period |
| `mlflow_experimento` (optional) | Path of the trace experiment; without it, the default lives in the installer's folder |

Rule thresholds live in `app/rules/thresholds.yaml` (see [Rules](RULES.md)). Part of the
configuration can be adjusted later, without a redeploy, on the **Admin and health** tab (see
[Operations](OPERATIONS.md)).

## 4. Step by step (production)

Run the commands from the repository root, in this order.

### Step 1: prerequisites and source layer

```bash
python install/prereqs.py --profile <profile>
```

The script asks before creating each item (use `--yes` to skip the prompts) and:

1. Tests reading the system tables used by the rules and lists the missing ones.
2. Checks the warehouse, the LLM endpoint and Databricks Apps availability.
3. Creates, if missing, the `schema_app`, `schema_controle` and `schema_fontes` schemas.
4. Creates the three product groups (`--adicionar-me` adds the installer to them; useful in demo).
5. Creates the source layer views (`CREATE OR REPLACE VIEW ... AS SELECT * FROM system...`).
6. Creates the executor secret scope. With automatic mode off, it stores the reserved key value
   `nao-configurado`: the bundle declares the secret resource and needs the key to exist; without an executor
   `client_id` the app ignores it, and `executor.py` replaces it with the real secret once automatic mode is on.
7. Creates the MLflow Tracing experiment if missing and writes its ID to `mlflow_experimento_id`.
8. Writes `app/les_config.yaml` (from the file given by `--config`, default `config/lakehouse-efficiency-studio.yaml`).

For a new installation start from `config/exemplo-producao.yaml` (the install package ships it in place of the demo
configuration) or from the customer example `install/config-<customer>.example.yaml`; product code never reads them.

### Step 2: executor SP (only with automatic mode on)

```bash
python install/executor.py --profile <profile> [--dias-segredo 30]
```

Creates (or reuses) the `sp-les-executor` service principal with workspace access and the
`databricks-sql-access` entitlement (required by the warehouse and SQL APIs used by auto-stop and quarantine), and no admin
rights, generates a short-lived OAuth secret (30 days by default), stores it in
`<secret_scope>/<secret_key>` and writes the application ID to `config/lakehouse-efficiency-studio.yaml`,
`app/les_config.yaml` (the application ID is not a secret; it takes effect on the next `bundle deploy`). It then issues a token
and fails if the SP is in the `admins` group.

Afterwards, grant the executor SP, by hand, only what the enabled actions need:

| Action | Executor SP permission |
|---|---|
| Auto-termination, cluster tag | `CAN_MANAGE` on the approved clusters |
| Pause job, job tag, move to job compute, turn on Photon | `CAN_MANAGE` on the approved jobs |
| Warehouse auto-stop | `CAN_MANAGE` on the approved warehouses |
| Table quarantine | `USE CATALOG`, `USE SCHEMA`, `SELECT`, `MODIFY` and `APPLY TAG` on the target tables, and `CAN_USE` on the app warehouse |
| Predictive optimization | `USE CATALOG`, `USE SCHEMA` and `MANAGE` on the target schemas |

Never grant workspace-wide permissions. For remote workspaces, an account admin adds the same SP as a
regular user and the host goes into `executor.workspaces`. More details in `install/executor.md`.

With `modo_automatico.global: desligado`, skip this step: `prereqs.py` already reserved the secret key the bundle
declares. Without a `client_id`, the app does not use the executor.

### Step 3: bundle deploy

The `prod` target has no fixed host: the CLI profile selects the hub workspace. Pass the variables
that have no default or differ from the default, with `--var` or, to avoid repeating them on every `bundle`
command (deploy, run, destroy), as `BUNDLE_VAR_<name>` environment variables:

```bash
export BUNDLE_VAR_warehouse_id=<warehouse-id>
export BUNDLE_VAR_app_name=<app_nome>                 # default: lakehouse-efficiency-studio
export BUNDLE_VAR_llm_endpoint=<endpoint>             # default: databricks-claude-sonnet-5-5
export BUNDLE_VAR_executor_secret_scope=<scope>       # default: les (same as executor.secret_scope)
databricks bundle deploy -t prod -p <profile>
```

The deploy creates the app with three resources: the warehouse (`CAN_USE`), the LLM endpoint
(`CAN_QUERY`) and the executor secret (`READ`). The app requests no user data scopes.

The daily synthetic-data regeneration job is declared only in the `demo` target of `databricks.yml`; the `prod`
target does not create it. `app/app.yaml` holds no instance values: the executor application ID and the MLflow
experiment come from `app/les_config.yaml`.

### Step 4: app SP grants and permissions report

```bash
python install/prereqs.py --profile <profile> --pos-deploy
```

The script looks up the service principal created for the app and:

1. Grants the app SP (reader SP) only the minimum: `USE CATALOG` on the catalog; `USE SCHEMA` and
   `SELECT` on the source schema; `USE SCHEMA`, `SELECT`, `MODIFY` and `CREATE TABLE` on the app and
   control schemas.
2. Sets the app permissions: `CAN_USE` for the users group and `CAN_MANAGE` for the admins group. If
   it finds a permission for `users`, `account users` or `all users`, it warns you to remove it.
3. Gives `CAN_EDIT` on the MLflow Tracing experiment only to the app SP (and, with `restringir_fontes`, recreates the
   source views with the app SP among the readers). The app is found by `app_nome`.
4. Writes the effective permissions report (section 5) and exits with code 2 if there is a problem.

For the dry-run and the live layer, the app SP must also be able to see the analyzed objects. Grant
the lowest level that allows reading each object (`CAN_VIEW` on jobs and warehouses, `CAN_ATTACH_TO`
on clusters) and `USE SCHEMA` plus `SELECT` (or `BROWSE`) on the tables and schemas that may receive
quarantine or predictive optimization.

### Step 5: start the app

```bash
databricks bundle run lakehouse_efficiency_studio -t prod -p <profile>
```

At startup the app creates any missing Delta tables and applies schema migrations.

### Step 6: verification

Open the app as a member of the admins group, go to **Admin and health** and click **Run check**.
Review sources and columns, the language model, the executor token in each workspace, writes to the
control schema and MLflow Tracing.

## 5. Permissions report

`--pos-deploy` writes `install/relatorio-permissoes-<YYYYMMDD>.md` with:

- the grants on each product schema (principal, privilege, and whether it is direct or inherited from
  the catalog or metastore);
- the app permissions;
- the identities (reader SP, executor SP and executor workspaces) and automatic mode status;
- **Problems**: broad direct grants, `SELECT` on the source views for anyone other than the app SP,
  and unexpected writers on the control schema. If there is any problem, the script exits with code 2;
- **Warnings**: the same cases when the grant is inherited. In that case the report recommends the
  dedicated catalog.

Keep the report with the change documentation. Run `--pos-deploy` again after fixing the grants.

## 6. MLflow Tracing (optional)

The app records AI calls (explanation and guide) as MLflow traces when two conditions hold: the
`mlflow-skinny` package is installed (already in `app/requirements.txt`) and there is an experiment in
`mlflow_experimento_id` (or in the `LES_MLFLOW_EXPERIMENT_ID` environment variable).

1. `prereqs.py` (before the deploy) creates the experiment (at `mlflow_experimento` or, without that key, at
   `/Users/<installer>/<app_nome>/traces`) and writes its ID to `mlflow_experimento_id`, which ships with the deploy.
2. `--pos-deploy` gives `CAN_EDIT` to the app SP. If the experiment changes, it asks to rerun prereqs, deploy and run.

Without an experiment, tracing is off and the app works the same. The Health tab shows the status.
Traces keep only the prompt with finding metadata and the response (see [Security](SECURITY.md)).

## 7. Demo installation

The `demo` target uses synthetic data and cheap real resources tagged `les_demo=true`. In
`config/lakehouse-efficiency-studio.yaml`, set `modo: demo`. Order:

```bash
python install/prereqs.py --profile <profile> --yes --adicionar-me   # schemas, groups and scope
python demo/recursos_reais.py --profile <profile> --disparar-falhas 5 # real resources with les_demo=true
python demo/gerar_sintetico.py --profile <profile>                   # preset synthetic data
python install/prereqs.py --profile <profile> --yes                  # views over the synthetic data
python install/executor.py --profile <profile>
databricks bundle deploy -t demo -p <profile>
python install/prereqs.py --profile <profile> --pos-deploy
databricks bundle run lakehouse_efficiency_studio -t demo -p <profile>
```

`demo/recursos_reais.py` creates, all tagged `les_demo=true`: a single-node all-purpose cluster with no
auto-termination (created and terminated right away), a serverless job scheduled every 6 hours that
fails on purpose, a 2X-Small serverless warehouse with a 60-minute auto-stop (stopped), a table for
quarantine and a schema without predictive optimization. The IDs are stored in
`demo/estado_demo.json`. In demo, `executor.py` gives the executor SP `CAN_MANAGE` only on these
resources.

`demo/gerar_sintetico.py` reads the preset (`demo/presets/varejo-streaming-pesado.yaml`) and writes
tables with the same columns as the system tables into `schema_sintetico`, covering 90 days up to the
generation date.

**Daily regeneration job** (`demo` target of `databricks.yml`): the
`les-demo-regenerar-sintetico` job runs every day at 05:30 (America/Sao_Paulo), on serverless, and
executes `demo/job_regenerar.py`, which calls the same generator. This keeps the rolling synthetic
data window fresh. It carries the `les_demo=true` tag and must not exist in production.

**Real and mixed sources in demo:** with `schema_fontes_real` set, `prereqs.py` also creates views over
the demo workspace's real system tables. These views return rows only to the installer and the app SP
(filter on `current_user()`), which keeps the "only the reader SP reads" rule even if the catalog
inherits broad grants.

## 8. Upgrades

To install a new version, update the repository, run `prereqs.py` if the configuration changed, then
run `bundle deploy` and `bundle run`. Tables carry a schema version (`<schema_controle>.versao_schema`)
and migrations run at app startup. Adjustments made on the Admin tab are preserved in
`<schema_controle>.configuracao`.

## 9. Uninstall

```bash
python install/uninstall.py --profile <profile> [--config <file>] [--apagar-auditoria | --tudo] [--yes]
databricks bundle destroy -t <target> -p <profile> --auto-approve
python install/uninstall.py --profile <profile> [--config <file>] --conferir
```

`uninstall.py` drops the source schema views and, in demo, the demo cluster and job (only if they
carry the `les_demo=true` tag). The audit trail is kept by default; `--apagar-auditoria` drops the
`auditoria`, `mudancas`, `achados` and `scans` tables in the app schema. `bundle destroy` removes the
app and, in demo, the regeneration job.

With `--tudo` (production only), `uninstall.py` also removes what the installation created: the product schemas
(only those carrying the "Lakehouse Efficiency Studio" comment written by `prereqs.py`, with everything inside,
audit included), the product groups, the secret scope, the executor SP in the workspace and the MLflow experiment.
`--conferir` lists what still exists (app, schemas, groups, secret scope, executor SP and experiment) and exits with
code 1 if anything is left; rehearsed on 11/30/2026 on a from-scratch installation. Always left behind: the executor
SP in the account and in remote workspaces (account console) and, in demo, the warehouse, quarantine table and
predictive optimization schema created by `demo/recursos_reais.py`.

## 10. Another instance in the same workspace and the customer package

**Another instance** (rehearsal, staging): use another `app_nome` (and `BUNDLE_VAR_app_name`), other schemas, groups
and secret scope, and a bundle target with another `root_path` (in a `resources/<name>.target.yml` file in your copy,
with `targets.<name>.workspace.root_path`), so deploy, `--pos-deploy` and `uninstall.py --tudo` never touch the other
instance.

**Customer package:** `python scripts/empacotar.py --saida <file.zip> --exemplo install/config-<customer>.example.yaml
--so-no-exemplo "<customer name>" --proibido <internal term> ...` builds the zip from the git files without the demo
(generator, presets, videos, screenshots), tests, development scripts, permission reports and other customers'
examples; it swaps the configuration for the production template, drops the `demo` target from `databricks.yml` and
the demo sections from the README and this guide, and exits with code 2 if any forbidden term shows up.
`MANIFESTO.txt` inside the zip lists the commit and the SHA-256 of each file.
