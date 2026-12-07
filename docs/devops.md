# DevOps & Platform Operations

## Infrastructure as code

| Resource | IaC | Notes |
|---|---|---|
| Resource groups, VNets, private endpoints, Key Vault, ADLS, Event Hubs | Bicep (or Terraform `azurerm`) | One module per landing-zone component; env parameter files |
| Databricks workspace, Unity Catalog metastore, storage credentials | Terraform `databricks` provider | Catalogs/schemas/grants as code |
| Databricks jobs | Asset Bundles | `job.json` is the Jobs API 2.1 shape the bundle renders |
| ADF | ARM export from Git | SHIR registered by script on DMZ hosts |
| Fabric capacity | Bicep (`Microsoft.Fabric/capacities`) | Workspaces and items via Git integration / REST |

## Repository conventions

* One repo, folders per runtime (`databricks/`, `fabric/`, `adf/`, `sql/`, `python/`, `powerbi/`).
* `python/` holds the **reference implementation** of every calculation; cloud notebooks are ports and are
  checked against it (same column names, same split dates, same thresholds).
* Pre-commit: ruff, end-of-file fixer, JSON validation, `nbstripout` for any `.ipynb`.

## Operational responsibilities (RACI excerpt)

| Activity | Platform | Data steward | BI team | ML owner | OT support |
|---|---|---|---|---|---|
| Pipeline incidents | R/A | C | I | I | C |
| Reason-code / master data changes | C | R/A | I | I | C |
| Semantic model changes | C | C | R/A | I | - |
| Model promotion | C | I | I | R/A | - |
| Edge gateway / SHIR host patching | C | - | - | - | R/A |

## Environments and data

* dev/test run on the synthetic generator (`python/generate_data.py --days 28` for smoke, 365 for full).
* Production data never flows to dev; test gets a masked 30-day sample (cost rates scrambled).

## SLOs (targets)

| SLO | Target | Measured by |
|---|---|---|
| Gold freshness (production facts) | 95% of hours < 60 min behind MES | watermark + job end times |
| Telemetry freshness (KQL) | 99% of minutes < 2 min end-to-end | `ingestion_time()` vs source `ts` |
| Report availability | 99.5% business hours | synthetic DAX query probe |
| Incident MTTR (P1 pipeline) | < 4 h | ticketing |
