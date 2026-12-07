# Cost Optimization

## Principles

1. **One copy of gold data** - Databricks writes Delta once; Fabric reads it via OneLake shortcuts; Power BI uses
   Direct Lake (no import refresh compute, no duplicated model storage); Tableau queries the same files via views.
2. **Right engine per latency** - seconds-level telemetry in Eventhouse (KQL), hourly batch in Databricks job
   clusters, interactive BI on Fabric capacity. Nothing streams 24/7 that only needs hourly freshness.
3. **Aggregate early for telemetry** - raw tag values live 30 days in KQL; the lakehouse keeps hourly aggregates
   (350,400 rows/year for 40 machines in the demo) instead of per-second data.

## Levers by component

| Component | Lever | Expected effect (target, to be measured) |
|---|---|---|
| Databricks | Job clusters (not all-purpose), autoscale 1-4, spot with fallback for ETL, Photon only on ETL cluster | Pay only for ~20-30 min/hour of compute |
| Databricks | `availableNow` Auto Loader instead of continuous streams; MERGE only trailing `rebuild_days` | Linear cost with new data, not history |
| Databricks | Liquid clustering on `date_key` + `OPTIMIZE` | Fewer files scanned per query |
| Fabric | Pause/scale F-SKU for dev/test outside business hours; separate BI capacity in prod only when CU contention is measured | Lower baseline CU spend |
| Fabric | V-Order on hot tables; Direct Lake instead of import | No refresh CU; faster transcoding |
| Eventhouse | Hot cache 31 days, retention 30 d raw / 400 d clean; materialized hourly view | Storage and query CU bounded |
| ADF | Tumbling 15 min windows with bounded queries; DIU 4; SHIR on existing DMZ VMs | Copy cost proportional to deltas |
| ML | Batch scoring hourly on the same job; no real-time endpoint | No always-on serving cost |
| LLM (optional) | Template fallback, one call per line per shift, small model tier | Predictable, capped token spend |

## FinOps practice

* Tags on every resource and job (`domain`, `workload`, `cost_center`, `env`) -> Azure Cost Management + Databricks
  `system.billing.usage` dashboards.
* Monthly unit-cost KPI: **platform cost per machine per month** and per active report user.
* Budgets with alerts at 80/100% per environment.

## Value side

Cost is judged against the cost of losses the platform makes visible. In the synthetic demo the model values
unplanned downtime at 37.6M and scrap at 8.6M currency units per year across 3 plants (`dashboard-screenshots/metrics.json`) -
a scale where a fraction of a percentage point of OEE dwarfs platform run cost. Real values depend on each
plant's cost rates and must be re-baselined.
