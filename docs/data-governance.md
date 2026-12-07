# Data Governance

## Operating model

| Role | Responsibility | Example in this platform |
|---|---|---|
| Data owner (per domain) | Accountable for definitions and access decisions | VP Operations (production, downtime), Maintenance director (CMMS), Supply chain director (inventory) |
| Plant data steward | Reason-code hygiene, master data (ideal cycle times, shift calendar) | Approves changes to `DimReasonCode.oee_treatment` and `DimMachine.base_ideal_ct_sec` |
| Platform team | Pipelines, DQ rules, access provisioning, cost | Owns `databricks/`, `fabric/`, `adf/` |
| CI / lean office | Owner of the metric contract | `metrics/metric_definitions.yml` (semver, PR-reviewed) |

## Governed definitions (the decisions that change the numbers)

| Decision | Rule | Where enforced |
|---|---|---|
| Planned vs. unplanned stop | `DimReasonCode.oee_treatment` (`EXCLUDED` / `AVAILABILITY`) - data, not DAX | Reason-code dimension, steward-approved |
| Preventive maintenance | Excluded from planned production time (counted as schedule loss). Sensitivity is published: OEE 78.61% vs 78.07% if PM were an availability loss | `python/oee.py` -> `oee_if_pm_counted_as_availability_loss` |
| Minor stops | Stops < 5 min are not reason-coded; they appear as performance loss | MES configuration + `oee.py` docstring |
| Quality | Time-weighted (good x ideal CT / total x ideal CT) so A x P x Q = OEE exactly; count scrap rate reported separately | `metric_definitions.yml` |
| Aggregation | Ratio of sums at every grain; averaging percentages is a defect | DAX, gold views, `test_metric_definitions.py` |
| Ideal cycle time | Nameplate/validated rate per machine x product; SCD2 on `DimMachine` so changes don't restate history | `03_gold_star_schema.py` |

## Data quality framework

| Severity | Behaviour | Examples (`sql/05_data_quality_checks.sql`) |
|---|---|---|
| BLOCK | Row quarantined in Silver; Gold publish (Direct Lake framing) stops | `good_le_total`, `time_balance_shift`, `mes_unplanned_reconciles_to_events`, `downtime_reason_code_known` |
| WARN | Loaded, flagged, counted in the DQ dashboard | `performance_le_100pct`, `sensor_physical_range`, `failure_events_have_work_order` |

Measured on the demo data: 18 checks, all BLOCK checks pass; `sensor_physical_range` (WARN) flags 182 readings -
the injected sensor glitches - which is the intended behaviour.

## Classification and retention

| Class | Data | Retention |
|---|---|---|
| Internal | Production, downtime, sensors, inventory | Gold 7 years (Delta + time travel 30 days); raw telemetry 30 days in `SensorRaw`, 400 days in `SensorClean` |
| Confidential | Cost rates (`downtime_cost_per_hour`, `standard_cost`), supplier performance | Column-level masking for non-finance roles |
| Personal (minimised) | Operator IDs are **not** ingested; work orders carry no technician names | Avoids works-council / GDPR scope for performance monitoring of individuals |

## Master data

Plant, line, machine, product and shift calendars come from an MDM extract (`mdm_*` Bronze tables). Machine
hierarchy changes (re-lining a machine) create a new SCD2 version; reports filter `is_current` for "as-is" and join
on validity for "as-was".
