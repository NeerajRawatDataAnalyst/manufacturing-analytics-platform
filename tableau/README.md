# Tableau coexistence

Many plants already run Tableau for shop-floor and engineering views. The platform does **not** force a migration:
Power BI (Direct Lake) is the enterprise/executive layer, Tableau stays where it is strong, and both read **the same
gold Delta tables** under **one metric contract**.

## Who uses what

| Use case | Tool | Source | Why |
|---|---|---|---|
| Executive / financial / AI Insights pages, RLS by plant | Power BI | Direct Lake semantic model on `lh_gold` | Org-wide distribution, Entra ID RLS, no import refresh |
| Plant-floor engineering analysis, ad-hoc CI / lean studies | Tableau | `wh_manufacturing.gold.*` views (Fabric Warehouse SQL endpoint) | Existing skills and workbooks; flexible exploration |
| Near-real-time andon / line status | Fabric Real-Time Dashboard | Eventhouse (`SensorHourly`, `fn_VibrationAnomalies`) | Seconds-level latency; neither BI tool is the right engine |

## Shared metric definitions (single contract)

The contract is [`metrics/metric_definitions.yml`](../metrics/metric_definitions.yml). Every metric names its DAX
measure and its gold view; `python/tests/test_metric_definitions.py` fails CI if either is missing.

| Metric | Formula (both tools) | Tableau rule |
|---|---|---|
| OEE | `SUM(fully_productive_minutes) / SUM(planned_production_minutes)` | Calculated field on the **additive columns** of `vw_oee_machine_shift`; never `AVG([oee])` |
| Availability | `SUM(run_minutes) / SUM(planned_production_minutes)` | same |
| Performance | `SUM(ideal_run_minutes) / SUM(run_minutes)` | same |
| Quality (time-weighted) | `SUM(fully_productive_minutes) / SUM(ideal_run_minutes)` | same |
| Scrap rate | `SUM(scrap_count) / SUM(total_count)` | same |
| MTBF / MTTR (h) | run hours / corrective WOs; corrective repair hours / corrective WOs | from `vw_reliability_machine` (aggregate the numerators, not the ratios) |
| Downtime Pareto | cumulative share of unplanned minutes by reason (`oee_treatment = AVAILABILITY`) | `vw_downtime_pareto` |
| Days of supply | on-hand value at last snapshot / avg daily consumption value (28 d) | `vw_inventory_days_of_supply`; never sum snapshots across days |
| Schedule adherence | `SUM(MIN(good, plan)) / SUM(plan)` | `adherent_qty` / `planned_qty` from `vw_oee_machine_shift` |

Tableau calculated field example (ratio of sums at any level of detail):

```
// OEE
SUM([fully_productive_minutes]) / SUM([planned_production_minutes])
```

## Governance

* Tableau connects with a service principal-backed SQL login scoped to the `gold` schema (read-only); plant-level
  restriction uses Tableau user filters fed from the same `SecurityUserPlant` mapping as Power BI RLS.
* Published data sources are certified only if they point at `gold.*` views; extracts from Bronze/Silver are not allowed.
* A monthly reconciliation query (`sql/04_kpi_queries.sql` -> `oee_by_plant`) is compared with the Power BI
  `OEE %` card; tolerance 0.1 pt (see `docs/monitoring.md`).
