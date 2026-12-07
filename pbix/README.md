# Power BI Reports — design specifications

> Status for every report below: **design spec — .pbix to be added**. No binary files are committed. All reports bind to the shared Direct Lake semantic model described in [`../powerbi/README.md`](../powerbi/README.md) with measures in [`../powerbi/measures.dax`](../powerbi/measures.dax).

## 1. Executive_Dashboard

| Item | Spec |
|---|---|
| Audience | COO, VP Operations, plant managers (RLS: Plant Scoped / Enterprise) |
| Pages | Executive Overview · Financial Analytics |
| Key visuals | KPI cards: `OEE %` vs `OEE Target %`, `Availability %`, `Performance %`, `Quality %`, `Cost of Poor Performance`, `Schedule Adherence %`, `Inventory Days of Supply`, `Supplier OTIF %`; plant matrix with conditional formatting; OEE loss waterfall (PPT → availability loss → performance loss → quality loss → fully productive minutes) |
| Measures | `OEE %`, `OEE vs Target pts`, `Downtime Cost`, `Scrap Cost`, `Availability/Performance/Quality Loss Minutes`, `OEE MoM pts` |
| Refresh | Direct Lake framing after gold pipeline (hourly for production facts) |

## 2. Operations_Dashboard

| Item | Spec |
|---|---|
| Audience | Plant managers, production supervisors, CI / lean engineers, maintenance |
| Pages | Operational Analytics · Trend Analysis · drill-through "Machine 360" |
| Key visuals | OEE by line × shift heat-map; downtime Pareto (bar = `Unplanned Downtime Minutes`, line = `Downtime Pareto Cumulative %`) with drill Level2 → Level3 reason; six-big-losses bar; MTBF/MTTR scatter by machine (bubble = failures); rolling 28-day OEE trend; scrap rate by product |
| Measures | `OEE %`, `Downtime Rank`, `Downtime Pareto Cumulative %`, `MTBF (h)`, `MTTR (h)`, `Inherent Availability %`, `PM Compliance %`, `Scrap Rate %`, `OEE % Rolling 28d` |
| Notes | Plant-floor near-real-time andon views stay in Tableau / Real-Time Dashboard (see `../tableau/README.md`); this report is shift-to-month analysis |

## 3. Forecasting_Dashboard

| Item | Spec |
|---|---|
| Audience | Planners, maintenance planners, supply chain |
| Pages | Forecasting · AI Insights |
| Key visuals | Daily good-unit actuals vs MPS-conditioned forecast (test window shaded) with MAPE/WAPE cards; machine risk table (`Max Risk Score`, last alert time, failure-mode hint from top features) with `Risk Threshold` slider; anomaly list from the KQL `series_decompose_anomalies` output; materials below safety stock and days of supply by plant |
| Measures | `Machines At Risk`, `Max Risk Score`, `Inventory Days of Supply`, `Materials Below Safety Stock`, `Supplier OTIF %` |
| Notes | Risk scores come from the Databricks batch-scoring job (`gold.machine_risk_score`); model version and scoring timestamp are shown on every visual tooltip for traceability |

## Page inventory (maps to dashboard-screenshots/README.md)

| # | Page | Report |
|---|---|---|
| 1 | Executive Overview | Executive_Dashboard |
| 2 | Operational Analytics | Operations_Dashboard |
| 3 | Financial Analytics | Executive_Dashboard |
| 4 | Trend Analysis | Operations_Dashboard |
| 5 | Forecasting | Forecasting_Dashboard |
| 6 | AI Insights | Forecasting_Dashboard |

> Reference architecture built on synthetic data for portfolio purposes. No client or production data is included.
