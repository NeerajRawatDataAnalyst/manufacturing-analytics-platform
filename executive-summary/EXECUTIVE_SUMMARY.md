# Executive Summary - Enterprise Manufacturing Analytics Platform

*Reference architecture with working demo code on synthetic data (3 plants, 12 lines, 40 machines, 12 months).*

## The problem

Plant performance data is split across MES (production, stops), SCADA/IoT (machine telemetry), CMMS (work orders)
and ERP (inventory, suppliers). Downtime is often logged manually with inconsistent reasons, OEE is computed
differently per site (frequently by averaging percentages), inventory risk is seen only when a line starves, and
maintenance is calendar-based. Leaders cannot answer "where do we lose capacity, what does it cost, and what will
fail next?" from one trusted source.

## The proposed solution

| Capability | What it delivers |
|---|---|
| One governed OEE | Availability x Performance x Quality from summed minutes and counts, identical in Power BI, Tableau, SQL and Python - enforced by an automated metric contract |
| Downtime Pareto by reason code | Governed reason-code hierarchy, MES totals reconciled to the event log every load |
| Predictive maintenance | 48-hour failure-risk score per machine from sensor trends, champion/challenger governed in MLflow |
| Inventory & supplier visibility | Days of supply, below-safety alerts, supplier on-time-in-full |
| Executive KPIs | Cost of downtime and scrap, schedule adherence, MTBF/MTTR, trend and forecast |
| Optional AI shift summaries | Designed with grounding guardrails; numbers come only from governed data |

**Technology:** Microsoft Fabric (OneLake, Lakehouse, Warehouse, Data Factory, Real-Time Intelligence), Databricks
(Delta Lake, PySpark, Feature Engineering, MLflow), Azure Data Factory with a self-hosted integration runtime in the
plant DMZ, Power BI in Direct Lake mode, Tableau retained for plant-floor analysis. OT networks stay protected: data
flows outbound only, and nothing in the cloud can write back to control systems.

## What the demo shows (measured on synthetic data)

| Result | Value |
|---|---|
| Portfolio OEE (ratio of sums) | 78.6% - A 94.3%, P 85.2%, Q 97.9%; plant range 75.3%-79.7% |
| Largest loss | Performance (slow cycles, minor stops): 1.83M of 2.81M lost minutes |
| Top downtime reason | Changeovers: 48.6% of unplanned stop minutes |
| Failure prediction | PR-AUC 0.74 vs 0.29 for a simple vibration rule; 75% of failures flagged, median 39 h ahead; sudden trips not detectable |
| Production forecast | 4.8% MAPE when conditioned on the production plan |
| Data quality | 18 automated checks, all blocking checks pass; injected sensor glitches caught |

These are synthetic results that prove the method works. They are not a forecast of any plant's results.

## Target outcomes (to be baselined per plant)

| Area | Target | How measured |
|---|---|---|
| Capacity | +2-5 OEE points in pilot plant within 12 months | Monthly OEE ratio-of-sums vs 3-month pre-go-live baseline |
| Reliability | 20-30% fewer unplanned failure minutes on monitored machines | CMMS corrective downtime per 1,000 run hours |
| Inventory | Fewer material-shortage stops at the same or lower days of supply | `UP-MT-SHT` minutes and days-of-supply trend |
| Reporting effort | Manual OEE/downtime spreadsheets retired | Hours per week spent on reporting (survey) |

## Investment shape and next step

Phased rollout: foundation (4-6 weeks) -> one-plant OEE MVP (6-8 weeks) -> telemetry and predictive maintenance in
shadow mode -> supply chain and finance -> scale-out per plant. **Recommended next step:** a 6-8 week OEE pilot on one
plant's MES data to establish the baseline every later benefit will be measured against.

> Reference architecture built on synthetic data for portfolio purposes. No client or production data is included.
