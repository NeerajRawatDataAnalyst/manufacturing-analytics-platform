# Monitoring & Observability

## What is monitored

| Signal | Source | Threshold / alert | Owner |
|---|---|---|---|
| Telemetry silence | KQL freshness query (`sensor_telemetry.kql` section 6) | Machine silent > 15 min during a scheduled shift | OT support |
| Ingestion lag | ADF run history + `etl.watermark.last_success_utc` | > 45 min behind for any plant | Platform on-call |
| Pipeline failures | ADF / Databricks job / Fabric pipeline run status | Any failed run after retries | Platform on-call |
| Job duration | Databricks job health rule `RUN_DURATION_SECONDS > 3600` | Warn | Platform |
| DQ BLOCK failures | Silver `quarantine_*` counts, `gold.vw_dq_block_failures` | > 0 -> model not reframed, page on-call | Data steward + platform |
| DQ WARN trends | `sql/05_data_quality_checks.sql` results history | 3x week-over-week increase | Data steward |
| Schema drift | Auto Loader `_rescued_data` rows | > 0 in 24 h | Source owner |
| Direct Lake fallback | Capacity Metrics app / DAX query events | Any DirectQuery fallback in prod | BI team |
| Capacity utilisation | Fabric Capacity Metrics | > 80% CU smoothed for 1 h | Platform |
| Model performance | Monthly event-level recall, false alerts / 1,000 running h | Recall < 0.6 or false alerts > 2x baseline | ML owner |
| Feature drift | `ml.feature_drift_psi` (batch scoring notebook) | PSI > 0.2 on any top-10 feature | ML owner |
| KPI reconciliation | Power BI `OEE %` vs `oee_by_plant` SQL | Difference > 0.1 pt | BI team |

## Tooling

* **Azure Monitor / Log Analytics** - ADF diagnostic logs, Databricks system tables (`system.lakeflow.job_run_timeline`), Key Vault audit.
* **Fabric Monitoring hub + Capacity Metrics app** - pipeline runs, semantic model framing, CU consumption.
* **Activator** - telemetry silence and anomaly alerts to Teams channels per plant.
* **Databricks Lakehouse Monitoring** (optional) on `gold.fact_machine_risk_score` for inference profiling.

## Local evidence in this repo

| Check | Where | Demo result |
|---|---|---|
| 18 DQ checks | `python python/run_sql.py` | All BLOCK pass; 1 WARN (182 injected sensor glitches) |
| KPI reconciliation SQL vs Python | `python/tests/test_sql.py::test_sql_oee_matches_python` | Pass (abs tol 1e-4) |
| Query latency (DuckDB, local) | `python/outputs/sql_results.json` | Star schema load 1.4 s; KPI queries 4-25 ms after first query |

## Runbooks (summary)

| Alert | First action |
|---|---|
| Telemetry silence | Check IoT Edge module health and OPC UA session; confirm machine state in MES before escalating |
| DQ BLOCK | Inspect quarantine table; fix source or reason-code master; re-run the job (idempotent MERGE) |
| Watermark stuck | Check SHIR node status and source SQL availability; never edit the watermark backwards manually |
| Direct Lake fallback | Identify the query / table; check row-count guardrails and security on SQL endpoint |
