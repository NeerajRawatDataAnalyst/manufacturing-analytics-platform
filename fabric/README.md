# Microsoft Fabric artefacts

| Path | Fabric item | Purpose |
|---|---|---|
| [`kql/sensor_telemetry.kql`](kql/sensor_telemetry.kql) | Eventhouse / KQL database | `SensorRaw` landing table + JSON mapping, update policy to `SensorClean`, hourly materialized view, `series_decompose_anomalies` detection, telemetry-silence check |
| [`warehouse/gold_views.sql`](warehouse/gold_views.sql) | Warehouse (T-SQL) | Gold KPI views (OEE ratio-of-sums, Pareto, MTBF/MTTR, cost of losses, days of supply, OTIF, DQ gate) for ad-hoc SQL and downstream consumers |
| [`pipelines/pl_gold_refresh.json`](pipelines/pl_gold_refresh.json) | Data pipeline | Databricks job -> V-Order maintenance -> DQ gate -> Direct Lake semantic model refresh |
| [`notebooks/nb_table_maintenance.py`](notebooks/nb_table_maintenance.py) | Notebook | Copies hot gold tables from shortcuts into Fabric-owned, V-Ordered Delta |

GUIDs in the pipeline JSON are placeholders; the shape follows a workspace export and must be re-validated
against the target tenant's export before deployment (activity type names evolve with the service).

## Workspace topology

| Workspace | Items | Capacity |
|---|---|---|
| `mfg-ingest-<env>` | Eventstream, Eventhouse (`kqldb_plant_telemetry`), Real-Time Dashboard, Activator | F-SKU shared |
| `mfg-data-<env>` | `lh_gold_shortcuts` (OneLake shortcuts to Databricks UC storage), `lh_gold`, `wh_manufacturing`, pipelines | F-SKU shared |
| `mfg-bi-<env>` | Direct Lake semantic model, reports, org app | F-SKU (separate in prod to isolate interactive load) |

`<env>` = dev / test / prod, promoted with Fabric deployment pipelines (see `docs/ci-cd.md`).

## Direct Lake semantic model notes

| Topic | Decision |
|---|---|
| Storage mode | Direct Lake on OneLake over `lh_gold` tables; no import copies, no scheduled refresh - the pipeline triggers *framing* only after the DQ gate passes |
| Table naming | Physical snake_case (`fact_production`), model display names PascalCase (`FactProduction`) to match `sql/01_star_schema_ddl.sql` and `powerbi/measures.dax` |
| Additive columns | `ideal_run_minutes` and `fully_productive_minutes` are materialised in gold so OEE = `DIVIDE(SUM, SUM)`; no calculated columns (unsupported in Direct Lake) |
| Fallback | Keep security in the semantic model (RLS on `DimPlant` / `DimMachine`). SQL-endpoint RLS or views force DirectQuery fallback; set `DirectLakeBehavior = DirectLakeOnly` in prod so a fallback fails loudly instead of slowing silently |
| Guardrails | `fact_sensor_hourly` (~350k rows/yr at 40 machines, ~35M at 4,000) is the only table that approaches SKU row limits; raw telemetry stays in Eventhouse, the model holds hourly only |
| Layout | V-Order + `OPTIMIZE` on Fabric-owned copies; Databricks liquid clustering on `date_key` keeps row groups date-pruned |
| Relationships | Single-direction many-to-one; `DimDate` marked as date table; `SecurityUserPlant` disconnected and used only in RLS DAX |
| SQL serving layer | Analysts and downstream apps read `wh_manufacturing.gold.*` views over the same Delta files - one copy of data, one metric contract shared with the Power BI model (`metrics/metric_definitions.yml`) |
