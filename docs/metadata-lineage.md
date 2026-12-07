# Metadata & Lineage

## Layers of lineage

| Scope | Tool | What is captured |
|---|---|---|
| Source -> landing | ADF + Microsoft Purview (ADF connection) | Copy activity lineage: on-prem table -> landing folder, run ID, rows copied |
| Landing -> Bronze -> Silver -> Gold -> features -> model | Unity Catalog lineage (automatic, table + column level) | Notebook/job that wrote each table; column derivations such as `fully_productive_minutes` |
| Model | MLflow + UC | Model version -> training run -> feature table versions -> code commit |
| Gold -> semantic model -> reports | Fabric lineage view / Purview scan of the Fabric tenant | Direct Lake model -> tables; reports -> measures |
| Row level | Lineage columns | `_source_file`, `_ingest_ts`, `_source_system` (Bronze); `model_version`, `scored_at` (risk scores); `run_id` in `etl.watermark` |

Purview scans Unity Catalog and the Fabric tenant so an analyst can trace the `OEE %` measure back to the MES table.

## Business metadata

* **Glossary**: OEE, Availability, Performance, Quality, TEEP, MTBF, MTTR, Days of Supply, OTIF - definitions
  copied from `metrics/metric_definitions.yml` (the contract is the source; the glossary is generated from it).
* **Reason-code hierarchy**: Level 1 (planned/unplanned) -> Level 2 category -> Level 3 reason, with OEE treatment and
  six-big-loss mapping, owned by the plant data steward.
* **Ownership tags** on every gold table (owner, steward, classification, refresh SLA) as UC table properties and
  Fabric endorsement (Certified for gold, Promoted for silver).

## Technical metadata conventions

| Convention | Example |
|---|---|
| Physical names snake_case; model names PascalCase | `gold.fact_production` -> `FactProduction` |
| Units in column names | `duration_minutes`, `vibration_mm_s`, `ideal_cycle_time_sec` |
| Keys | `date_key` int yyyymmdd; natural business keys for dims (`machine_id`) with SCD2 validity on `dim_machine` |
| Comments | `COMMENT ON COLUMN` in DDL / UC for every gold column |

## Impact analysis example

Changing `DimReasonCode.oee_treatment` for `UP-SU-CHG` (changeover) from AVAILABILITY to EXCLUDED would raise
reported OEE. Lineage shows the affected objects: `vw_downtime_pareto`, `vw_oee_*` (via planned production time
definition in MES), DAX `Unplanned Downtime Minutes`, `Downtime Cost`, and the Executive/Operational pages - so the
change goes through the metric-contract PR process, not a silent master-data edit.
