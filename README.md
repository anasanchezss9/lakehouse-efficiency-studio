# Lakehouse Efficiency Studio

> *A Databricks App that customers install in their own account to find and fix waste (cost, engineering and
> governance) from the system tables, with AI explanations, step-by-step guides, and safe, audited, one-click
> reversible automatic fixes. UI in English (default) and Portuguese (switch in the header).*

![Overview](docs/img/01-visao-geral.png)

A Databricks App that the customer's platform team installs and operates to find and fix waste in the Databricks
environment. It reads the account's system tables (through a views layer), finds cost, governance and engineering
opportunities in one workspace or all of them, explains each finding with the workspace's Foundation Model API,
and offers two correction modes:

- **Step by step:** a guide generated from templates plus AI (UI, SQL, CLI/API, code). Changes nothing.
- **Apply automatically:** dry-run with diff, approval, execution by a separate service principal (the executor SP),
  auditing in Delta and in `system.access.audit`, and one-click rollback. Only for low-risk actions, within the guard
  rails, and only if the installation has not turned it off.

Generic product: organization, cloud, currency, discount, chargeback tag, external orchestrator, actions and the
automatic mode come from `config/lakehouse-efficiency-studio.yaml`. The interface is in English (default) and
Portuguese (PT / EN selector in the header; the choice is remembered in the browser).

## What it checks

Cost and rightsizing: all-purpose share and production jobs on all-purpose compute (C01, C02), auto-termination
(C03), low CPU / memory (C04), warehouse auto-stop and idle clusters (C05, C21, C40), job frequency (C06), Photon
cost versus benefit (C16), on-demand workers where spot serves (C43), serverless and performance mode (C34, C41),
anomaly alerts (C42), and budgets per area (C36).

Governance and freshness: tables written and rarely or never read (C07, C08, C46), Data Classification (C09),
untagged spend (C10), Predictive Optimization and external tables (C12), storage from MERGE (C24), and data
freshness versus consumption (C45).

Engineering: failing jobs (C14), external runs (`SUBMIT_RUN`, C15), SDP candidates (C19), streaming on shared
all-purpose compute (C32), job guard rails (C33), partitioning and Liquid Clustering (C25), and ingestion cost (C35).

The full list, thresholds and formulas are in `docs/en/RULES.md` and `app/rules/thresholds.yaml`.

## Demo tour (videos)

Each video is produced from real screens of the demo app. The nine demos cover how the app works, all-purpose to
job compute, Photon, idle clusters, a job that always fails, a table written and never read, data freshness, the
full lineage map, and the prioritization matrix. The videos are not stored in this repository; links are listed in
the Field Toolbox catalog entry.

## Install and run

1. Read `docs/en/INSTALLATION.md` and `docs/en/SECURITY.md` before anything else.
2. Edit `config/lakehouse-efficiency-studio.yaml` for your installation (organization, currency, warehouse, groups).
3. Run the preparation script, which checks the workspace, creates the views layer and writes the generated config:

   ```
   python install/prereqs.py --profile <profile>
   ```

4. Deploy the bundle and run the app:

   ```
   databricks bundle deploy -t <target> -p <profile> --var warehouse_id=<id>
   python install/prereqs.py --profile <profile> --pos-deploy
   databricks bundle run lakehouse_efficiency_studio -t <target> -p <profile>
   ```

5. The optional executor service principal (only for automatic fixes) is created with `install/executor.py`. See
   `install/executor.md`.

Operating and updating: `docs/en/OPERATIONS.md`. Rules and thresholds: `docs/en/RULES.md`.

## Security model

- The app's service principal only reads: SELECT on the views layer, and writes only to its own schema.
- The executor service principal is not an admin and receives CAN_MANAGE only on the objects approved for action.
- Automatic actions go through dry-run, approval, audit and rollback. Resource types with bundle, Terraform, or
  external run control stay in step-by-step mode.
- The AI (Foundation Model API) receives metadata and metrics only, never business data.

## Language

The interface and the AI answers follow the language selected in the header (EN or PT). The default is set by
`idioma_padrao` in the configuration. The Portuguese README is in [README_pt.md](README_pt.md).

## License

See `LICENSE` and `NOTICE`.
