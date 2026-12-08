# Security

## OT/IT segmentation (Purdue / ISA-95, IEC 62443 zones and conduits)

| Level | Zone | Assets | Allowed flows |
|---|---|---|---|
| 0-2 | Cell / area control | Sensors, PLCs, drives, HMIs | Only to L3 historian/SCADA on the plant control network |
| 3 | Site operations | SCADA/historian, MES, CMMS SQL | To L3.5 brokers only; no direct internet |
| 3.5 | IT/OT DMZ | IoT Edge gateway (OPC UA client), ADF self-hosted IR (2 nodes) | **Outbound** 443 to Azure private endpoints; reads from L3 on fixed ports (OPC UA 4840, SQL 1433) |
| 4-5 | Enterprise / cloud | ADF, Databricks, Fabric, Power BI | **No inbound path into L0-L3**; no write-back to control systems |

Design rules:
* Data flows **up** only. The analytics platform is read-only towards OT; any future closed-loop use (e.g. setpoint
  recommendations) would go through MES with operator confirmation, never directly to PLCs.
* DMZ hosts are hardened, patched in OT maintenance windows, and monitored by the OT SOC (Defender for IoT sensor on the SPAN port).
* SHIR uses a read-only SQL login per source; the IR auth key is rotated quarterly.

## Identity and access

| Layer | Mechanism |
|---|---|
| Users | Entra ID groups per role and plant; conditional access (compliant device, MFA); PIM for admin roles |
| Services | Managed identities (ADF -> ADLS / control DB, Databricks access connector -> storage); one Key Vault secret (on-prem SQL reader) |
| Databricks | Unity Catalog grants: `bronze`/`silver` engineers only; `gold` SELECT to BI service principals; `ml` to ML engineers |
| Fabric | Workspace roles (Admin/Member restricted to platform team), OneLake security on `lh_gold`, item permissions for the semantic model |
| Power BI | RLS role *Plant Scoped* on `DimPlant` and `DimMachine` via `SecurityUserPlant` + `USERPRINCIPALNAME()`; *Enterprise* role for COO/finance |
| Fabric Warehouse (SQL) | Read-only access on `gold` schema for analysts and downstream apps; plant scoping from the same mapping |

## Network and data protection

* Private endpoints for ADLS, Key Vault, Event Hubs, Databricks (VNet injection, secure cluster connectivity / no public IP).
* Fabric: tenant setting "Azure Private Link" for prod; managed private endpoints from Fabric Spark to ADLS.
* Encryption at rest with platform keys by default; customer-managed keys (Key Vault) for the landing storage account.
* TLS 1.2+ everywhere; SQL linked service uses `encrypt: mandatory`.
* Cost rates are confidential: column masking in UC, hidden in the model for non-finance roles (OLS).

## Secrets and code

* No secrets in Git (this repo contains none). CI runs secret scanning and blocks on findings.
* Key Vault references in ADF; Databricks secret scopes backed by Key Vault if needed.

## Threats considered

| Threat | Mitigation |
|---|---|
| Ransomware pivot from IT to OT via data integration | Outbound-only DMZ brokers, no inbound rules, separate AD forests/credentials for OT |
| Credential theft of SQL reader | Read-only, source-IP-restricted to SHIR nodes, rotated, Key Vault audit |
| Over-exposure of cross-plant data | RLS by plant tested in CI with `Test as role`; quarterly access recertification |
| Prompt injection into LLM summaries | No free text in fact pack, output numeric grounding, no tool/write access |
