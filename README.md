# Aurora Retail · Databricks spend and waste, found and fixed

Large Databricks accounts collect waste that nobody has time to look for: all-purpose clusters that stay on for
jobs, clusters without auto-termination, jobs that fail on every run, tables written every hour and read almost
never. Each one is small; together they are the bill. The platform team has to explain that bill and cut it, but
the evidence is spread across system tables, the workspace APIs and the people who own each resource.

The studio reads the usage data that Databricks already records, finds each opportunity with a monthly estimate,
counted once across the cascade of findings, and has the AI explain it in business language. Fixing is a choice:
a step-by-step guide that changes nothing, or an automatic fix for low- and medium-risk cases, with dry-run,
approval by a second person, audit in Delta and in the Databricks audit log, and one-click rollback. Nothing changes
without review, and the estimates are not presented as measured savings until billing confirms them.

Everything runs on synthetic data: Aurora Retail (a fictitious company), its six workspaces, the spend and the
findings come from a demo preset, and the automatic actions only touch the demo's own resources.

> **Languages.** The app opens in English. The **PT | EN** switch in the header changes the language, and the choice
> is remembered in the browser; the default is set by `idioma_padrao` in the configuration. The Portuguese README is
> [README_pt.md](README_pt.md). The AI answers follow the language on the screen. Chargeback tags, the names of the
> synthetic resources and the currency (BRL, set by the installation) are values from the account, so they stay as data.

Two minutes of the app ([video, MP4](docs/media/demo5-table-quarantine-en.mp4)): a table that is written every hour
and read almost never, the lineage that shows who writes and who reads it, and the quarantine applied as a tag and a
comment that the app rereads to confirm, with the rollback one click away.

Shorter clips, one per screen:

- [How the app works](docs/media/demo0-how-the-app-works-en.mp4) (1:48): what it reads, what it fixes on its own and with which identity.
- [Freshness](docs/media/demo6-freshness-en.mp4) (1:52): how often each table is written compared with how often it is read.
- [Full freshness map](docs/media/demo7-full-freshness-map-en.mp4) (1:29): every workspace on one graph, down to a single node.
- [Priority matrix](docs/media/demo8-priority-matrix-en.mp4) (1:24): each finding by gain and effort, to pick what to do first.

## Results

Figures on the Overview of the demo app, for the synthetic preset: 30 days, six workspaces, the Synthetic source, at
list price (the installation's discount is still 0, as the app warns).

| Measure | Result |
|---|---|
| Monthly spend, list price | R$ 383,750 |
| Potential savings per month (estimate) | R$ 221,911, about 58% of the spend |
| Findings | 245; 100 of them have a fix in the catalog |
| All-purpose share of the spend | 52.4% |
| Quick wins (high gain, low effort) | 12 findings, R$ 100,721 per month in cascade |

The estimates are the app's, not a measured saving. The measured effect of a fix appears in billing a few hours later,
and the app shows it only then.

## Architecture

![Architecture: the platform team and the approver, the Databricks App with the rules engine, the AI layer and the fix engine, the read identity and the SQL warehouse, the execution identity and the workspaces, system tables, Unity Catalog, the Delta audit trail and the Databricks audit log](docs/img/arquitetura.svg)

- The platform team signs in with SSO and sees the app only if it belongs to the usage group. The approver must be
  someone other than the requester.
- The app reads usage data with a read identity (the app's service principal) through a views layer over the system
  tables, on a SQL warehouse.
- The AI layer explains findings and writes the guides. It receives only metadata and metrics, and has no write
  permission.
- In automatic mode, the fix engine simulates the change (dry-run), waits for approval on medium-risk changes, and only
  then the execution identity applies it. The execution identity is a dedicated service principal that is not an admin
  and can manage only the approved objects.
- Each change is written to the Delta audit trail (before, after, who requested, who approved, who ran) and to
  `system.access.audit`, linked by a `change_id`.

## The app

The app checks cost (all-purpose share, auto-termination, idle clusters, Photon against its benefit, job frequency),
governance (tables written and rarely or never read, untagged spend, data freshness against consumption) and
engineering (failing jobs, streaming on shared all-purpose compute, partitioning and Liquid Clustering). The full list,
thresholds and formulas are in [docs/en/RULES.md](docs/en/RULES.md) and `app/rules/thresholds.yaml`.

**Overview.** Spend, potential savings and the findings by compute type and by workspace.

![Overview: monthly spend, potential savings, spend by compute type and by workspace](docs/img/01-visao-geral-en.png)

**Findings.** Each row has the check, the object, the savings per month, the confidence and how it can be fixed:
step by step, or automatic (simulated in the demo).

![Findings table with the checks, the savings per month and how to fix each one](docs/img/02-achados-en.png)

**Ease × gain matrix.** Each open finding sits between the savings it gives and the effort to fix it, so the team
starts with the quick wins.

![Ease × gain matrix with the quadrants Quick win, Project, Routine and Defer](docs/img/03-matriz-en.png)

## How to run

Read the installation guide and the security model first: [docs/en/INSTALLATION.md](docs/en/INSTALLATION.md) and
[docs/en/SECURITY.md](docs/en/SECURITY.md).

```bash
# 1. Edit the installation settings: organization, currency, warehouse, groups
#    config/lakehouse-efficiency-studio.yaml
# 2. Prepare the workspace: checks it, creates the views layer and writes the generated config
python install/prereqs.py --profile <profile>
# 3. Deploy the bundle and start the app
databricks bundle deploy -t <target> -p <profile> --var warehouse_id=<id>
python install/prereqs.py --profile <profile> --pos-deploy
databricks bundle run lakehouse_efficiency_studio -t <target> -p <profile>
# 4. Optional, only for automatic fixes: the executor service principal (see install/executor.md)
python install/executor.py --profile <profile>
```

Operating and updating: [docs/en/OPERATIONS.md](docs/en/OPERATIONS.md). Rules and thresholds:
[docs/en/RULES.md](docs/en/RULES.md).

## How it was built

The app already had a PT | EN switch. The English version made English the default, translated the wording that was
still raw (object types, on/off values) and rewrote the documentation in English. These are the decisions that shaped it:

- **Words that are data stay as data.** Object types and on/off values were translated in the screens, but chargeback
  tags, synthetic resource names and the BRL currency were kept as the installation records them.
- **Automatic fixes come from a closed catalog.** The app never runs a free-form change. Resource types managed by a
  bundle, by Terraform or by an external orchestrator stay in step-by-step mode, because a change made through the API
  would be undone on the next deployment.
- **Faster is not always cheaper.** The Photon check weighs the speed gain against the higher DBU rate per hour, and
  recommends measuring one run before deciding.
- **Quarantine, not deletion.** A table in quarantine gets a tag and a comment with the date, and the original comment
  is kept for rollback. Reads and the producer keep working.
- **The app rereads the state it changed.** After applying a fix, a re-scan checks the object's current state through
  the API, and the finding shows as resolved.

## Caveats

- Synthetic data. Aurora Retail is fictitious, and the spend, the findings and the savings in the demo are generated by
  a preset. They are not a customer's numbers.
- The values are at list price, without the contract discount. Set the discount in the configuration before showing
  any value to a customer.
- The savings are estimates. A measured saving only appears when billing has the usage hours, which can take hours.
- Medium-risk changes require a second person in the approvers group. In a single-user demo they stay awaiting approval.
- The Genie Code integration (continuing a fix in the notebook code) is the second phase and is not in this build.
