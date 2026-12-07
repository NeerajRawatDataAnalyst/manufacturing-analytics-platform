# Disaster Recovery & Business Continuity

## Targets

| Tier | Component | RPO | RTO | Rationale |
|---|---|---|---|---|
| 1 | Plant-floor operations | n/a | n/a | Plants run on MES/SCADA; analytics outage must never stop production |
| 2 | Gold tables + semantic model (daily KPIs) | 1 h | 8 h | Shift and daily management reviews |
| 2 | Risk scoring | 1 h | 24 h | Calendar-based PM continues as fallback |
| 3 | Bronze/Silver history, ML experiments | 24 h | 72 h | Rebuildable from landing + sources |
| 3 | Raw telemetry (KQL) | 15 min buffered at edge | 24 h | Edge buffers; hourly historian export is the backfill path |

## Mechanisms

| Layer | Protection |
|---|---|
| Edge | IoT Edge store-and-forward (configurable, e.g. 72 h) when cloud is unreachable; historian keeps source of truth |
| On-prem extraction | Watermark design - after an outage the next run copies the whole gap; no manual intervention |
| Landing (ADLS) | RA-GZRS (geo-redundant, read access in paired region); soft delete 14 days; immutability policy on `landing/` 30 days |
| Delta tables | Time travel (30 days) + `VACUUM RETAIN 168 HOURS`; deep clone of gold to the DR region daily |
| Unity Catalog / Databricks | Workspace config as code (Terraform, bundles); secondary-region workspace pre-provisioned, jobs paused |
| Fabric | OneLake BCDR setting enabled on the capacity (data replicated to paired region); items in Git; deployment pipelines re-create workspaces |
| Power BI | TMDL in Git; Direct Lake models re-point to the DR lakehouse via deployment rules |
| ML models | UC registry metadata + artefacts in geo-redundant storage; champion version recorded in Git release notes |
| Control DB | Azure SQL geo-replication / auto-failover group |

## Recovery runbook (region loss)

1. Declare DR; freeze changes.
2. Enable DR Databricks workspace jobs against the replicated landing storage (read from RA-GZRS secondary).
3. Restore gold from the latest deep clone; re-run the Gold job for the gap window (`rebuild_days` parameter).
4. Fabric: fail over capacity per OneLake BCDR procedure, rebind semantic model, run framing.
5. Validate: DQ BLOCK = 0, KPI reconciliation SQL vs DAX within 0.1 pt, RLS test for two plants.
6. Communicate to plant managers; resume normal schedule.

## Testing

* Semi-annual DR exercise in test environment; measured RTO/RPO recorded against targets.
* Quarterly restore test of a single gold table from time travel and from deep clone.
