# Enterprise Manufacturing Analytics Platform — Reference Architecture

**One governed view of plant performance — OEE, downtime, reliability, inventory and failure risk — from fragmented MES, SCADA/IoT, CMMS and ERP data.**

![Microsoft Fabric](https://img.shields.io/badge/Microsoft%20Fabric-OneLake%20%7C%20RTI-0078D4)
![Databricks](https://img.shields.io/badge/Databricks-Delta%20%7C%20MLflow-FF3621?logo=databricks&logoColor=white)
![Azure Data Factory](https://img.shields.io/badge/Azure%20Data%20Factory-Self--hosted%20IR-0062AD)
![Delta Lake](https://img.shields.io/badge/Delta%20Lake-Medallion-00ADD4)
![PySpark](https://img.shields.io/badge/PySpark-ETL-E25A1C?logo=apachespark&logoColor=white)
![Power BI](https://img.shields.io/badge/Power%20BI-Direct%20Lake-F2C811?logo=powerbi&logoColor=black)
![Tableau](https://img.shields.io/badge/Tableau-Coexistence-E97627?logo=tableau&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![Tests](https://img.shields.io/badge/pytest-57%20passed-brightgreen)

---

## Executive Summary

A reference architecture and working demo for multi-plant manufacturing analytics. Hybrid ingestion (ADF
self-hosted IR in the plant DMZ, IoT Edge to Fabric Real-Time Intelligence) feeds a Databricks Delta medallion;
the gold star schema is served through OneLake to Power BI in Direct Lake mode and to Tableau via Fabric Warehouse
views — **one copy of data, one metric contract**. A predictive-maintenance model (Databricks Feature Engineering +
MLflow, champion/challenger) scores failure risk 48 h ahead.

Everything that can run locally does: a deterministic generator (3 plants, 12 lines, 40 machines, 12 months),
OEE library, ML training, DuckDB star schema with KPI queries and 18 DQ checks, and 57 pytest tests.
One-page CIO/CDO view: [`executive-summary/EXECUTIVE_SUMMARY.md`](executive-summary/EXECUTIVE_SUMMARY.md).

## Business Challenge

| Pain point | Consequence |
|---|---|
| MES, SCADA/IoT, ERP and CMMS data in separate silos | No single answer to "where do we lose capacity and what does it cost?" |
| Manual, inconsistent downtime logging | Pareto analysis untrustworthy; CI effort aimed at the wrong losses |
| OEE computed differently per site (often by averaging percentages) | Plants cannot be compared; numbers argued about, not acted on |
| Poor inventory visibility | Shortages found when a line is already starved; buffer stock used as insurance |
| Calendar-based maintenance | Failures between PM intervals; PM spent on healthy machines |
| Executives receive spreadsheets days late | Decisions on stale, unreconciled data |

## Solution Architecture

```mermaid
flowchart LR
    subgraph Plant["Plant (Purdue L0-L3)"]
        SCADA["SCADA / historian"]
        MES["MES SQL"]
        CMMS["CMMS"]
    end
    subgraph DMZ["IT/OT DMZ (L3.5)"]
        EDGE["IoT Edge (OPC UA)"]
        SHIR["Self-hosted IR"]
    end
    ERP["ERP"]
    subgraph Cloud["Azure + Microsoft Fabric"]
        EH["Event Hubs -> Eventstream"]
        KQL["Eventhouse (KQL)"]
        ADF["Azure Data Factory"]
        LND["ADLS landing"]
        DBX["Databricks: Delta medallion, features, MLflow"]
        OL["OneLake: shortcuts + lh_gold"]
        WH["Fabric Warehouse gold views"]
        PBI["Power BI (Direct Lake)"]
        TAB["Tableau"]
        RTD["Real-Time Dashboard + Activator"]
    end
    SCADA --> EDGE --> EH --> KQL --> RTD
    MES --> SHIR --> ADF --> LND
    CMMS --> SHIR
    ERP --> ADF
    LND --> DBX --> OL
    OL --> PBI
    OL --> WH --> TAB
```

- **Hot path (seconds):** OPC UA telemetry -> Event Hubs -> Eventstream -> Eventhouse; `series_decompose_anomalies` + Activator alerts.
- **Warm path (15-60 min):** watermark copies via ADF SHIR -> Auto Loader Bronze -> Silver (DQ) -> Gold star -> features -> batch risk scoring.
- **Serving:** OneLake shortcuts expose Databricks gold to Fabric; Direct Lake model for Power BI; Warehouse views for Tableau.
- Six architecture views (Business, Solution, Data, ETL, Analytics, Security): [`architecture/README.md`](architecture/README.md).

## Data Architecture

```mermaid
flowchart LR
    L["Landing (Parquet/CSV)"] --> B["Bronze: append-only + lineage columns"]
    B --> S["Silver: typed, deduped, BLOCK rules -> quarantine"]
    S --> G["Gold star schema"]
    G --> F["ml.machine_hourly_features"]
    F --> R["gold.fact_machine_risk_score"]
    subgraph Star["Gold star"]
        FP["FactProduction (machine x shift)"]
        FD["FactDowntime (stop segment)"]
        FS["FactSensorHourly (machine x hour)"]
        FI["FactInventorySnapshot (plant x material x day)"]
        DM["DimDate, DimPlant, DimLine, DimMachine SCD2, DimShift, DimReasonCode"]
    end
    G --> Star
```

| Layer | Contents | Rules |
|---|---|---|
| Bronze | Raw MES/CMMS/ERP/SCADA extracts | Auto Loader `availableNow`, schema evolution, `_rescued_data`, `_source_file`, `_ingest_ts` |
| Silver | Conformed entities | Latest-wins dedupe on business keys, typed, BLOCK rules quarantine rows, `MERGE` upserts |
| Gold | Star schema per `sql/01_star_schema_ddl.sql` | Additive minutes stored (`ideal_run_minutes`, `fully_productive_minutes`); no percentages at fact grain; `DimMachine` SCD2 |

## Analytics Architecture

```mermaid
flowchart LR
    G["Gold Delta (OneLake)"] --> SM["Direct Lake semantic model + RLS by plant"]
    G --> V["Warehouse gold views"]
    C["metrics/metric_definitions.yml"] -. CI contract .-> SM
    C -. CI contract .-> V
    SM --> P["6 Power BI pages"]
    V --> T["Tableau plant-floor workbooks"]
    M["MLflow @champion"] --> RS["Risk scores"] --> SM
    SM --> FPK["Shift fact pack -> LLM summary (optional)"]
```

The semantic model ([`powerbi/README.md`](powerbi/README.md)) and the Tableau views compute every KPI from the
same additive columns; `python/tests/test_metric_definitions.py` fails the build if a governed metric is missing in
DAX or in either gold-view dialect.

## Technology Stack

| Layer | Technology | Why chosen |
|---|---|---|
| OT ingestion | IoT Edge (OPC UA), Event Hubs, Fabric Eventstream | Outbound-only from the DMZ; standard industrial protocol |
| Real-time store | Fabric Eventhouse (KQL) | Native time-series functions (`make-series`, `series_decompose_anomalies`), update policies, cheap hot cache |
| Hybrid batch ingestion | Azure Data Factory + self-hosted IR | Mature on-prem SQL connector, watermark pattern, Key Vault integration |
| Storage format | Delta Lake on ADLS / OneLake | ACID MERGE, time travel, one format read by Databricks, Fabric and Tableau |
| Engineering | Databricks (PySpark, Auto Loader, Unity Catalog) | Incremental ingestion, lineage, governance, job orchestration |
| ML | Databricks Feature Engineering + MLflow (UC registry) | Point-in-time feature lookups, model lineage, alias-based champion/challenger |
| Serving | OneLake shortcuts, Lakehouse, Fabric Warehouse | Zero-copy access to Databricks gold; T-SQL for Tableau/ad-hoc |
| Orchestration | Databricks Jobs (API 2.1) + Fabric Data pipeline | Job for compute DAG; Fabric pipeline gates Direct Lake framing on DQ |
| BI | Power BI Direct Lake, Tableau | Import-free performance for enterprise; Tableau kept where it already works |
| Local reference | Python 3.12, pandas, scikit-learn, statsmodels, DuckDB, pytest | Reviewers can run every calculation without cloud accounts |

## Data Engineering

### Sources

| System | Entities (synthetic equivalents in `sample-data/`) | Rows (demo, 12 months) |
|---|---|---|
| MES | Production per machine x shift; reason-coded downtime events | 29,397; 24,697 |
| SCADA / historian | Hourly vibration, temperature, pressure, motor current | 350,400 (Parquet, 3 plant partitions) |
| CMMS | Corrective + preventive work orders | 781 (271 failures, 16 averted by PM) |
| ERP | Daily inventory snapshots; supplier deliveries (POs) | 4,380; 307 |
| MDM | Plants, lines, machines, products, shifts, reason codes, materials, suppliers | 3 / 12 / 40 / 12 / 3 / 13 / 12 / 8 |

The generator simulates Weibull failures on scheduled hours with failure-mode-specific degradation ramps
(bearing -> vibration + temperature, fluid -> pressure loss, electrical -> current spikes), ~20% sudden trips with no
precursor, PM that sometimes catches degradation, benign vibration episodes (false-positive pressure), supplier
lateness that drives material-shortage downtime, and injected sensor glitches/dropouts.

### ETL Pipeline

ADF [`pl_mes_incremental_copy`](adf/pipeline/pl_mes_incremental_copy.json): control-table driven `ForEach` ->
capture `MAX(last_modified)` -> bounded copy `old < col <= new` -> advance watermark via stored procedure (never
backwards). Runs per plant through that plant's SHIR; idempotent on failure.

### ELT Pipeline

Databricks job [`job.json`](databricks/workflows/job.json): `01_bronze_ingest` -> `02_silver_conform` ->
`03_gold_star_schema` -> condition task on the gold DQ status -> `04_feature_engineering` -> optional
`05_train_register_mlflow` -> `06_batch_scoring`. Fabric [`pl_gold_refresh`](fabric/pipelines/pl_gold_refresh.json)
then V-Orders hot tables, checks `gold.vw_dq_block_failures`, and reframes the Direct Lake model only on success.

### Data Quality

18 rules in [`sql/05_data_quality_checks.sql`](sql/05_data_quality_checks.sql), mirrored as Silver expectations:

| Severity | Rules (examples) | Action |
|---|---|---|
| BLOCK (12) | `good_le_total`, `time_balance_shift`, `mes_unplanned_reconciles_to_events`, `downtime_reason_code_known`, `inventory_non_negative` | Quarantine; stop publish |
| WARN (6) | `performance_le_100pct`, `sensor_physical_range`, `sensor_hour_completeness`, `failure_events_have_work_order` | Flag + trend |

### Data Validation

- MES shift unplanned minutes must equal the sum of downtime-event segments (< 0.5 min) — tested and enforced in Gold.
- SQL OEE (DuckDB) equals Python OEE per plant to 1e-4 (`test_sql.py`).
- Performance > 100% is flagged, never capped (wrong ideal cycle time is a master-data defect).
- Generator determinism: identical SHA-256 across runs (`test_generator.py`).

### Monitoring

Telemetry silence (KQL), watermark lag, job health rules, DQ trends, schema drift via `_rescued_data`, Direct Lake
fallback, capacity CU, feature drift (PSI) and model event recall — see [`docs/monitoring.md`](docs/monitoring.md).

### Performance Tuning

- Facts keep additive minutes so every aggregate is a simple `SUM` (Direct Lake / VertiPaq friendly).
- Liquid clustering on `date_key` (+ `machine_id` for sensors); V-Order on Fabric-owned copies of hot tables.
- Gold MERGE limited to the trailing `rebuild_days` window; Auto Loader `availableNow` instead of always-on streams.
- Raw telemetry stays in Eventhouse; the model holds hourly aggregates only (keeps `FactSensorHourly` within Direct Lake guardrails).
- Locally: star schema loads into DuckDB in 1.4 s; 14 KPI queries run in 4-25 ms each after a 680 ms first query.

## BI & Semantic Model

### KPIs

| KPI | Definition | Grain-safe formula |
|---|---|---|
| Availability | Run time / planned production time | `SUM(run_minutes) / SUM(planned_production_minutes)` |
| Performance | Ideal run time / run time | `SUM(total_count x ideal_CT) / SUM(run_minutes)` |
| Quality | Fully productive / ideal run time (time-weighted) | `SUM(good x ideal_CT) / SUM(total x ideal_CT)` |
| OEE | A x P x Q = fully productive / planned production time | `SUM(fully_productive_minutes) / SUM(planned_production_minutes)` |
| TEEP | OEE x planned / calendar time | `SUM(fully_productive) / calendar minutes` |
| MTBF | Run hours per corrective failure | `SUM(run_minutes)/60 / COUNT(corrective WO)` |
| MTTR | Repair hours per corrective failure | `SUM(corrective downtime)/60 / COUNT(corrective WO)` |
| Downtime Pareto | Cumulative share of unplanned minutes by reason code | running sum / total, `oee_treatment = AVAILABILITY` |
| Scrap rate | Scrapped / total units | `SUM(scrap) / SUM(total)` |
| Days of supply | On-hand value / avg daily consumption value (28 d) | last snapshot only (semi-additive) |
| Schedule adherence | Volume delivered against plan, no offsetting | `SUM(MIN(good, plan)) / SUM(plan)` |
| Supplier OTIF | On-time and in-full receipts | `AVG(on_time x in_full)` |

### Key DAX

Full set (40+ measures) in [`powerbi/measures.dax`](powerbi/measures.dax).

```dax
// OEE from summed minutes - never an average of percentages
Availability % = DIVIDE ( [Run Minutes], [Planned Production Minutes] )
Performance % = DIVIDE ( [Ideal Run Minutes], [Run Minutes] )
Quality % = DIVIDE ( [Fully Productive Minutes], [Ideal Run Minutes] )
OEE % = DIVIDE ( [Fully Productive Minutes], [Planned Production Minutes] )

MTBF (h) = DIVIDE ( [Run Minutes] / 60, [Failures] )
MTTR (h) = DIVIDE ( [Corrective Repair Minutes] / 60, [Failures] )

Downtime Pareto Cumulative % =
VAR CurrentMinutes = [Unplanned Downtime Minutes]
VAR Reasons =
    ADDCOLUMNS ( ALLSELECTED ( DimReasonCode[level3_reason] ), "@Minutes", [Unplanned Downtime Minutes] )
VAR Cumulative = SUMX ( FILTER ( Reasons, [@Minutes] >= CurrentMinutes ), [@Minutes] )
RETURN
    IF ( NOT ISBLANK ( CurrentMinutes ), DIVIDE ( Cumulative, SUMX ( Reasons, [@Minutes] ) ) )

Scrap Rate % = DIVIDE ( [Scrap Count], [Total Count] )

Schedule Adherence % =
DIVIDE (
    SUMX ( FactProduction, MIN ( FactProduction[good_count], FactProduction[planned_qty] ) ),
    [Planned Qty]
)

Inventory Days of Supply = DIVIDE ( [Inventory On Hand Value], [Avg Daily Usage Value 28d] )

// RLS role "Plant Scoped" - table filter expression on DimPlant (same rule on DimMachine)
// DimPlant[plant_id] IN CALCULATETABLE ( VALUES ( SecurityUserPlant[plant_id] ),
//                                        SecurityUserPlant[user_upn] = USERPRINCIPALNAME () )
```

### Semantic Model

Direct Lake on `lh_gold`; star with single-direction many-to-one relationships; `DimDate` marked; RLS roles
*Plant Scoped* (DimPlant + DimMachine, since `FactSensorHourly` relates only to machine) and *Enterprise*. No
calculated columns; framing triggered only after the DQ gate. Details: [`powerbi/README.md`](powerbi/README.md),
[`fabric/README.md`](fabric/README.md).

### Dashboard Pages

| # | Page | Purpose and key visuals |
|---|---|---|
| 1 | Executive Overview | Plant health vs 80% target: OEE/A/P/Q cards, plant matrix, OEE loss waterfall, adherence, days of supply |
| 2 | Operational Analytics | Where minutes go: line x shift heat-map, downtime Pareto by reason code, six big losses, MTBF/MTTR scatter |
| 3 | Financial Analytics | Cost of downtime and scrap by plant, reason and product; Cost of Poor Performance trend |
| 4 | Trend Analysis | Monthly and rolling 28-day OEE, MoM deltas, shift comparison, scrap trend |
| 5 | Forecasting | Daily output actual vs plan-conditioned forecast with MAPE/WAPE, days of supply, supplier OTIF |
| 6 | AI Insights | Machine risk table with threshold slider, alert lead times, KQL anomalies, shift summary |

Report specs: [`pbix/README.md`](pbix/README.md) · page list and measured values: [`dashboard-screenshots/README.md`](dashboard-screenshots/README.md).

### Executive Reporting

Executive_Dashboard is distributed as a Power BI org app with RLS; a monthly PDF subscription goes to the COO;
Activator pushes telemetry and risk alerts to plant Teams channels; the optional shift-summary module produces a
grounded handover note per shift ([`docs/llmops.md`](docs/llmops.md)).

## Dashboard Snapshots
Report designs rendered from the demo's measured metrics on synthetic data; .pbix files are design specs in /pbix.

**Executive Overview**

![Executive Overview](dashboard-screenshots/01-executive-overview.png)

**Operational Analytics — OEE by line, downtime Pareto**

![Operational Analytics — OEE by line, downtime Pareto](dashboard-screenshots/02-operational-analytics.png)

## Security

- **OT/IT segmentation (Purdue):** IoT Edge and SHIR sit in the L3.5 DMZ, outbound 443 only; no inbound path into L0-L3; analytics never writes back to control systems.
- **Identity:** Entra ID groups + PIM; managed identities for ADF/Databricks; the single on-prem SQL credential lives in Key Vault.
- **Data access:** Unity Catalog grants by layer; Fabric workspace roles + OneLake security; Power BI RLS by plant; Tableau read-only on `gold`.
- **Network:** private endpoints (ADLS, Key Vault, Event Hubs), Databricks VNet injection with no public IP, TLS enforced.
- Details: [`docs/security.md`](docs/security.md).

## Governance

- Metric contract (`metrics/metric_definitions.yml`) enforced in CI across DAX and both SQL dialects.
- Planned vs unplanned decided by governed `DimReasonCode.oee_treatment`, owned by plant data stewards.
- BLOCK/WARN DQ framework with quarantine; Purview + Unity Catalog lineage from MES table to report measure.
- No operator-level personal data ingested. Details: [`docs/data-governance.md`](docs/data-governance.md), [`docs/ai-governance.md`](docs/ai-governance.md).

## Scalability

| Dimension | Approach |
|---|---|
| More plants | One SHIR + watermark rows per plant; reason-code harmonisation via master data; RLS automatically scoped |
| More machines / higher frequency | Telemetry scales in Eventhouse; lakehouse stores hourly aggregates (40 -> 4,000 machines = 0.35M -> 35M rows/yr) |
| More history | Delta partition pruning via clustering; Gold rebuild window bounded by `rebuild_days` |
| More consumers | Direct Lake + separate prod BI capacity; Tableau on Warehouse views; no extract copies |
| More models | Feature table reused; UC registry aliases per model; batch scoring in the same job |

## Cost Optimization

- One copy of gold data (OneLake shortcuts, Direct Lake, Tableau over views) — no import refresh compute.
- Job clusters with autoscale and spot-with-fallback for ETL; hourly `availableNow` instead of 24/7 streaming.
- Telemetry retention tiers (30 d raw / 400 d clean / hourly forever) and a materialized hourly view.
- Fabric dev/test capacity paused out of hours; FinOps tags and unit cost per machine. Details: [`docs/cost-optimization.md`](docs/cost-optimization.md).

## Demo Results

All numbers below were **measured** by the code in this repo on the synthetic dataset (seed 42, calendar 2025) and are
stored in [`dashboard-screenshots/metrics.json`](dashboard-screenshots/metrics.json). They demonstrate the method; they
are not claims about any real plant.

**OEE (ratio of sums over 29,397 machine-shifts)**

| Scope | Availability | Performance | Quality | OEE |
|---|---|---|---|---|
| All plants | 94.27% | 85.19% | 97.88% | **78.61%** |
| P1 Precision Machining | 94.58% | 86.03% | 98.00% | 79.74% |
| P2 Stamping & Assembly | 94.58% | 85.65% | 97.91% | 79.31% |
| P3 Packaging | 93.16% | 82.83% | 97.62% | 75.32% |

- TEEP 49.1%; schedule adherence 93.8%; scrap rate 2.31%; best line L04 83.1%, worst L12 74.5%.
- Losses: availability 0.75M min, performance 1.83M min, quality 0.22M min — performance (slow cycles + minor stops) is the biggest bucket.
- Downtime Pareto: changeover 48.6% of unplanned minutes; top 3 (changeover, jams, material shortage) 73.8%.
- Reliability: 271 failures, MTBF 761.7 run-hours, MTTR 4.35 h.
- Average-of-percentages anti-pattern gives 78.58% vs 78.61% here (balanced shifts hide the error; the hand-computed test shows 60% vs 84% when shift lengths differ).
- Cost of losses (synthetic rates): downtime 37.6M, scrap 8.6M currency units.

**Predictive maintenance** (failure within 48 h; train Jan-Jul, validation Aug-Sep, test Oct-Dec with 48 h embargo; 55,924 test running-hours, 4.6% positive)

| Model | PR-AUC | Precision | Recall | F1 |
|---|---|---|---|---|
| HistGradientBoosting, `class_weight="balanced"` (threshold 0.734 from validation) | **0.738** | 0.911 | 0.646 | 0.756 |
| Baseline: vibration z-score rule | 0.293 | 0.328 | 0.590 | — |

Event level: 73 test failures; 75.3% alerted within the 48 h before failure (100% of failures with a degradation
precursor, 0% of sudden trips); median first-alert lead 38.9 h; 2.9 false-alert hours per 1,000 running hours.
Synthetic degradation is cleaner than real sensor data — expect lower precision in a real plant.

**Production forecast** (daily good units, test Oct-Dec)

| Model | MAPE | WAPE |
|---|---|---|
| Linear regression on MPS planned minutes + day-of-week | **4.8%** | **4.6%** |
| Seasonal naive (t-7) | 6.4% | 14.8% |
| Holt-Winters additive | 9.6% | 17.0% |

**Engineering:** 57 pytest tests pass; 18 DQ checks (all BLOCK pass, `sensor_physical_range` WARN flags the 182 injected
glitches); `sample-data/` 7.6 MB.

## Target Outcomes & Business Impact

Targets for a real deployment — none are measured results.

| Dimension | Target outcome | How measured |
|---|---|---|
| Strategic | One trusted performance view across plants; CI investment directed by Pareto, not anecdote | % of CI projects selected from the Pareto; executive survey on data trust |
| Operational | +2-5 OEE points in the pilot plant in 12 months; 20-30% fewer unplanned failure minutes on monitored machines | Monthly OEE (ratio of sums) vs 3-month pre-go-live baseline; corrective downtime per 1,000 run hours |
| Financial | Lower cost of poor performance (downtime + scrap); lower material-shortage stops at equal or lower days of supply | `Cost of Poor Performance` vs baseline at fixed cost rates; `UP-MT-SHT` minutes |
| Technology | Gold data < 60 min behind MES for 95% of hours; zero report-breaking DQ incidents | Watermark + job telemetry; DQ BLOCK incident count |
| Data maturity | 100% of downtime reason-coded with governed codes; manual OEE spreadsheets retired | Share of stop minutes with valid Level-3 reason; reporting hours per week |

## Key Learnings & Design Decisions

### Technical
- Store **additive minutes** in facts and compute ratios at query time — the only way OEE is right at every grain in DAX, SQL and Tableau.
- Time-weighted quality keeps A x P x Q = OEE exact for mixed products; count-based scrap rate is reported separately.
- Leakage control is designed in: trailing windows only, labels from CMMS report time, time-based split with an embargo equal to the horizon — and tested.

### Architecture
- Databricks for engineering/ML, Fabric for real-time, serving and BI; OneLake shortcuts avoid a second copy.
- Hot path (KQL) and warm path (Delta) are separate on purpose: seconds-level andon and hourly KPIs have different engines and SLAs.
- Gate Direct Lake framing on DQ so reports keep showing the last good load instead of a half-loaded day.

### Governance
- "Is it planned?" is master data (`oee_treatment`), not DAX logic — stewards can change policy with lineage and review.
- A versioned metric contract tested in CI prevents Power BI and Tableau drifting apart.
- PM-as-planned vs PM-as-loss is published as a sensitivity (78.61% vs 78.07%) rather than argued.

### Stakeholder
- Plant managers trust numbers they can reconcile: MES shift totals must equal the downtime log before anything publishes.
- Show the minutes behind every percentage (loss waterfall) — conversations move from "your OEE is wrong" to "which loss do we attack".
- Keep Tableau where engineers already use it; standardise the metric, not the tool.

### Cost Optimization
- Direct Lake + shortcuts remove import refresh and duplicate storage; hourly `availableNow` beats always-on streaming for warm data.
- Keep raw telemetry in KQL with short retention; the lakehouse needs hourly aggregates only.

### Scalability
- Per-plant SHIR and watermark rows make onboarding a configuration task.
- SCD2 on machines lets cycle-time master data change without restating history.

### AI Adoption
- Start with an honest baseline: the model beats a vibration rule by 0.45 PR-AUC, but sudden trips stay invisible — say so up front.
- Choose thresholds on validation, report event-level recall and lead time; planners care about "how many failures, how early".
- LLM summaries verbalise governed numbers only; a numeric grounding check with a template fallback keeps them safe.

## Enterprise Frameworks

- [Data Governance](docs/data-governance.md) · [AI Governance](docs/ai-governance.md) · [Security (OT/IT, Purdue)](docs/security.md)
- [Monitoring](docs/monitoring.md) · [CI/CD](docs/ci-cd.md) · [DevOps](docs/devops.md)
- [MLOps](docs/mlops.md) · [LLMOps — shift summaries](docs/llmops.md) · [Metadata & Lineage](docs/metadata-lineage.md)
- [Disaster Recovery](docs/disaster-recovery.md) · [Cost Optimization](docs/cost-optimization.md) · [Roadmap](docs/roadmap.md)

## Repository Structure

```
manufacturing-analytics-platform/
├── README.md
├── .gitignore
├── architecture/README.md            # 6 Mermaid views: business, solution, data, ETL, analytics, security
├── adf/                              # hybrid ingestion: SHIR, linked services, datasets, watermark pipeline, control SQL
├── databricks/                       # 01 bronze .. 06 batch scoring notebooks + workflows/job.json (Jobs API 2.1)
├── fabric/                           # KQL (RTI), Warehouse T-SQL gold views, data pipeline, maintenance notebook
├── powerbi/                          # measures.dax + semantic model / RLS / Direct Lake notes
├── pbix/README.md                    # report design specs (no binaries)
├── tableau/README.md                 # coexistence + shared metric definitions
├── metrics/metric_definitions.yml    # metric contract tested in CI
├── sql/                              # star schema DDL, local loader, gold views, KPI queries, DQ checks (DuckDB)
├── python/                           # generator, OEE, predictive maintenance, SQL runner, shift summary, tests
│   ├── outputs/                      # measured JSON outputs from the last run
│   └── tests/                        # 57 pytest tests
├── sample-data/                      # synthetic CSV + Parquet sensors (7.6 MB)
├── dashboard-screenshots/            # README (6 pages) + metrics.json (measured)
├── executive-summary/EXECUTIVE_SUMMARY.md
└── docs/                             # 12 framework documents
```

## Quick Start

Windows / PowerShell, from the repository root:

```powershell
python -m venv .venv      # Python 3.12; or call it by full path, e.g. & "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe" -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r python\requirements.txt

.\.venv\Scripts\python.exe python\generate_data.py            # ~5 s  -> sample-data\
.\.venv\Scripts\python.exe python\oee.py                      # OEE, Pareto, MTBF/MTTR -> python\outputs\oee_summary.json
.\.venv\Scripts\python.exe python\predictive_maintenance.py   # ~25 s -> python\outputs\model_metrics.json
.\.venv\Scripts\python.exe python\run_sql.py                  # DuckDB star schema, KPI queries, DQ checks
.\.venv\Scripts\python.exe python\shift_summary.py --plant P1 --date 2025-10-14 --shift A
.\.venv\Scripts\python.exe python\export_dashboard_metrics.py # -> dashboard-screenshots\metrics.json
.\.venv\Scripts\python.exe -m pytest python\tests -q           # 57 passed
```

Cloud deployment (not exercised in this repo): import `databricks/` via Repos or an Asset Bundle and create the job
from `databricks/workflows/job.json`; apply `fabric/kql/sensor_telemetry.kql` in an Eventhouse; run
`fabric/warehouse/gold_views.sql` in the Warehouse; import `adf/` into a Git-integrated factory.

> Reference architecture built on synthetic data for portfolio purposes. No client or production data is included.
