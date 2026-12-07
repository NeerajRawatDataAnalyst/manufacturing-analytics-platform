# Azure Data Factory - hybrid ingestion (on-prem MES / CMMS / ERP)

Git-integrated ADF layout (`pipeline/`, `dataset/`, `linkedService/`, `integrationRuntime/`), deployable with the
ADF ARM export or `az datafactory` / Bicep. No secrets are stored here: the only credential is resolved from Key
Vault at runtime; Azure-side connections use the factory's managed identity.

| File | Purpose |
|---|---|
| `integrationRuntime/shir-plant-p1.json` | Self-hosted IR (2 nodes, HA) in the plant IT/OT DMZ - one per plant |
| `linkedService/ls_mes_sqlserver.json` | On-prem SQL Server via SHIR, read-only login, Key Vault secret, TLS enforced |
| `linkedService/ls_adls_landing.json` | ADLS Gen2 landing zone (managed identity) |
| `linkedService/ls_control_azuresql.json` | Control DB with `etl.watermark` (managed identity) |
| `pipeline/pl_mes_incremental_copy.json` | Lookup table list -> ForEach (4 parallel) -> new watermark -> bounded copy -> advance watermark |
| `sql/watermark_control.sql` | Control table + `etl.usp_update_watermark` (never moves backwards or to NULL) |

## Watermark pattern

```
old_wm  = etl.watermark.watermark_value                  (Lookup)
new_wm  = MAX(watermark_column) at source                (Lookup, captured BEFORE the copy)
copy    WHERE col > old_wm AND col <= new_wm             (bounded -> rows committed during the copy are picked up next run)
advance watermark_value = new_wm                         (only after Copy succeeded)
```

* **Idempotent:** a failed run does not advance the watermark; the re-run copies the same window again. Bronze
  is append-only and Silver deduplicates on business keys (latest `_ingest_ts` wins), so duplicates are harmless.
* **Late corrections** (MES supervisors editing a shift report) are captured because the watermark is
  `last_modified_utc`, not the business date; Gold re-merges the trailing 7 days.
* **Deletes** are not visible to a watermark copy. Sources that hard-delete need CDC (SQL Server CDC ->
  `cdc.fn_cdc_get_net_changes_*`) or a periodic key reconciliation; listed as a gap in `docs/roadmap.md`.

## Schedule and network

* Tumbling-window trigger every 15 min per plant (`concurrency: 1` prevents overlapping windows).
* SHIR nodes sit at Purdue level 3.5, connect **outbound 443** to the ADF control plane and the ADLS private
  endpoint; MES SQL is reached on 1433 inside the plant network only. No inbound firewall rule from IT/cloud to OT.
* SCADA telemetry does **not** go through ADF: OPC UA -> IoT Edge -> Event Hubs -> Fabric Eventstream
  (`fabric/kql/sensor_telemetry.kql`); the hourly historian export lands in `landing/scada/sensor_hourly/`.
