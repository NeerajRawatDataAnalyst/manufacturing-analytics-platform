# CI/CD

## Branching and environments

Trunk-based: short-lived feature branches -> PR to `main` -> automatic deploy to **dev** -> manual approval to
**test** -> manual approval (change ticket) to **prod**. Three isolated environments per tool:

| Tool | dev / test / prod isolation | Promotion mechanism |
|---|---|---|
| Databricks | Separate workspaces or catalogs (`mfg_dev`, `mfg_test`, `mfg`) | Databricks Asset Bundles (`databricks bundle deploy -t <env>`), job definition from `databricks/workflows/job.json` |
| ADF | One factory per env, Git-integrated in dev only | ARM template export from `adf_publish` + parameter files, or `@microsoft/azure-data-factory-utilities` npm build |
| Fabric | One workspace set per env | Fabric Git integration (dev) + deployment pipelines with deployment rules (connections, lakehouse IDs) |
| Power BI model | Same as Fabric | TMDL in Git; deployment pipeline rebinds Direct Lake to the env's `lh_gold` |
| KQL | Eventhouse per env | `.kql` scripts applied by pipeline (idempotent `create-merge` / `create-or-alter`) |

## Pipeline stages (GitHub Actions or Azure DevOps)

| Stage | Steps | Gate |
|---|---|---|
| Validate (every PR) | `ruff` lint; `pytest python/tests` (57 tests, ~15 s locally); JSON schema check of pipeline/job JSON; `test_metric_definitions` contract test; secret scan | All green |
| Build | Bundle validate; ADF ARM export; TMDL / BPA rules (Tabular Editor Best Practice Analyzer) | No BPA errors (e.g. no bidirectional relationships, no `AVERAGE` of percentages) |
| Deploy dev | Bundle deploy, ARM deploy, Fabric Git sync | Smoke job run on 28-day synthetic dataset |
| Deploy test | Same artefacts, test parameters | DQ BLOCK = 0 on test data; KPI reconciliation SQL vs DAX |
| Deploy prod | Approval + change record | Post-deploy smoke: one job run, model framing, RLS test as two plant users |

## What CI proves locally in this repo

```powershell
.\.venv\Scripts\python.exe -m pytest python/tests -q
```

* OEE maths (hand-computed cases), ratio-of-sums vs average anti-pattern.
* Feature leakage (perturbing the future does not change past features), label horizon, time-split embargo.
* Generator determinism and physical invariants; MES <-> event-log reconciliation.
* SQL layer builds in DuckDB, BLOCK checks pass, SQL OEE equals Python OEE.
* Every governed metric exists in DAX and in both gold-view dialects.
* Notebook format and JSON artefact validity (`test_artifacts.py`).

## ML-specific CD

Model code ships with the bundle; model *versions* are promoted by aliases (`@challenger` -> `@champion`) in the UC
registry, not by redeploying code (see `docs/mlops.md`).
