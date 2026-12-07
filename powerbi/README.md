# Power BI Semantic Model — Manufacturing Analytics (design spec)

**Mode:** Direct Lake on the Gold Lakehouse (`lh_gold`) · **Measures:** [`measures.dax`](measures.dax) · **Report specs:** [`../pbix/README.md`](../pbix/README.md)

## Tables and relationships (star, single-direction, many-to-one)

| Fact | Grain | Relationships (fact → dim) |
|---|---|---|
| FactProduction | machine × date × shift | DimDate (date_key), DimShift, DimPlant, DimLine, DimMachine, DimProduct |
| FactDowntime | stop-event segment per shift | DimDate, DimShift, DimPlant, DimLine, DimMachine, DimReasonCode |
| FactSensorHourly | machine × hour | DimDate, DimMachine (no plant_id → RLS rule also on DimMachine) |
| FactInventorySnapshot | plant × material × day (semi-additive) | DimDate, DimPlant, DimMaterial |
| FactSupplierDelivery | PO line | DimDate (order_date_key), DimSupplier, DimMaterial, DimPlant |
| FactMaintenanceWorkOrder | work order | DimDate (reported_date_key), DimMachine, DimPlant |
| FactMachineRiskScore | machine × scoring run | DimMachine, DimDate |

Disconnected tables: `SecurityUserPlant` (RLS mapping, sourced from Entra ID group export), `Risk Threshold` (what-if parameter, default 0.73 — the validation-selected threshold from the ML run).

`DimDate` is marked as the date table on `calendar_date`. All facts relate to every conformed dimension directly (true star) so RLS on `DimPlant` propagates without bidirectional filters.

## KPI rules baked into the model

| Rule | Why |
|---|---|
| OEE and components = `DIVIDE(SUM, SUM)` over additive minutes | Averaging shift/line percentages weights a 30-min shift like a 450-min one |
| Quality is time-weighted (`fully_productive / ideal_run`) | Keeps A × P × Q = OEE exact for mixed products; count-based scrap rate reported separately |
| `oee_treatment` on DimReasonCode decides planned vs. availability loss | OEE policy is governed data, not hidden DAX logic |
| Inventory measures take the last snapshot in context | Snapshots are semi-additive; summing days inflates stock |
| Days of supply is value-based | Materials have different UoM (kg, m², each) |
| MTBF uses MES run time, MTTR uses CMMS corrective WOs | Calendar-time MTBF overstates reliability on 2-shift plants |

## Row-level security

| Role | Filter | Members |
|---|---|---|
| Plant Scoped | `DimPlant[plant_id]` and `DimMachine[plant_id]` IN the user's plants from `SecurityUserPlant` via `USERPRINCIPALNAME()` | plant managers, maintenance leads, shift supervisors |
| Enterprise | none | COO, supply chain, finance, central CI team |

Direct Lake notes:
- RLS defined in the **semantic model** keeps Direct Lake queries in Direct Lake mode. If security is instead enforced in the **SQL analytics endpoint** (SQL-granular RLS/OLS), Direct Lake-on-SQL models fall back to DirectQuery for affected queries — keep security in the model (or use OneLake security with Direct Lake on OneLake) and set `DirectLakeBehavior` deliberately.
- Fallback guardrails: Direct Lake has per-capacity-SKU limits (rows per table, model size in memory). `FactSensorHourly` is the risk table; the model only exposes hourly aggregates (raw telemetry stays in Eventhouse/KQL), and gold tables are V-Order optimised with regular `OPTIMIZE`.
- Framing: the gold refresh pipeline triggers a semantic-model refresh (framing) only after DQ BLOCK checks pass, so reports never show a half-loaded day.

## Validation

`OEE Check A x P x Q` must equal `OEE %` at every grain; the same numbers must match `sql/04_kpi_queries.sql` (`oee_by_plant`) which is asserted in `python/tests/test_sql.py` against the Python implementation.
