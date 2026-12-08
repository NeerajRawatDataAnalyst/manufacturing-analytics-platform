# Roadmap

| Phase | Duration (indicative) | Scope | Exit criteria |
|---|---|---|---|
| 0. Foundation | 4-6 weeks | Landing zone, private networking, SHIR in one plant DMZ, Unity Catalog, Fabric workspaces, CI/CD skeleton | Synthetic data flows end to end in dev |
| 1. OEE MVP (pilot plant) | 6-8 weeks | MES + reason codes -> star schema; OEE, downtime Pareto, MTBF/MTTR; Executive + Operational pages; RLS | Plant manager uses the report in daily tier meetings; SQL vs DAX reconciliation < 0.1 pt |
| 2. Reliability + telemetry | 6-8 weeks | IoT Edge + Eventhouse, anomaly detection, CMMS integration, feature table, PdM model in shadow mode | 8 weeks of shadow scoring with planner feedback |
| 3. Supply chain + finance | 4-6 weeks | ERP inventory, supplier OTIF, days of supply, cost of downtime/scrap; Financial page | Finance signs off cost rates and Cost of Poor Performance |
| 4. Scale-out | 2-4 weeks per plant | Remaining plants (SHIR per plant, reason-code harmonisation), certified Warehouse SQL views for analysts | All plants on one metric contract |
| 5. AI expansion | ongoing | PdM in production (champion/challenger), forecast in planning, LLM shift summaries pilot | Model card metrics hold in production for 3 months |

## Known gaps in this reference implementation

| Gap | Plan |
|---|---|
| Cloud artefacts (notebooks, pipeline JSON, KQL) are not executed against live services here | Deploy to a dev tenant; validate against workspace exports |
| Hard deletes at source are invisible to watermark copy | SQL Server CDC or periodic key reconciliation |
| Sudden trips (~20% of failures) are undetectable from hourly features | Sub-minute PLC fault/alarm streams in KQL; event-sequence features |
| Synthetic data is cleaner than reality (labels perfectly linked to CMMS) | Label-quality workflow: technicians confirm failure mode on work orders |
| Shift summary uses a template; no LLM endpoint integrated | Phase 5 pilot with grounding gate and golden-set evaluation |
| `.pbix` reports are design specs only | Build from `pbix/README.md` against the Direct Lake model |
| Energy per unit and OEE-to-sustainability KPIs | Add metering data (kWh per machine) as a new fact |
