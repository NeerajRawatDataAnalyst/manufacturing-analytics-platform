# Architecture views

Six views of the same reference architecture: Business, Solution, Data, ETL, Analytics, Security.
All diagrams are Mermaid and render on GitHub.

## 1. Business architecture

Capabilities and the decisions they serve.

```mermaid
flowchart LR
    subgraph Stakeholders
        COO["COO / VP Operations"]
        PM["Plant managers"]
        MNT["Maintenance & reliability"]
        SC["Supply chain & planning"]
        FIN["Finance"]
    end
    subgraph Capabilities
        OEE["OEE monitoring"]
        PA["Production analytics"]
        DT["Downtime Pareto by reason code"]
        PDM["Predictive maintenance"]
        INV["Inventory & supplier visibility"]
        EXE["Executive KPIs & cost of losses"]
        LLM["Shift summaries (optional, design)"]
    end
    subgraph Decisions
        D1["Where to deploy CI / lean effort"]
        D2["Which machine to service this week"]
        D3["Expedite or re-plan material"]
        D4["Capex vs. maintenance trade-off"]
    end
    COO --> EXE --> D4
    PM --> OEE --> D1
    PM --> DT --> D1
    MNT --> PDM --> D2
    SC --> INV --> D3
    FIN --> EXE
    PA --> D1
    LLM --> PM
```

## 2. Solution architecture

```mermaid
flowchart LR
    subgraph OT["Plant OT network (Purdue L0-L3)"]
        PLC["PLCs / sensors"]
        SCADA["SCADA / historian"]
        MES["MES (SQL Server)"]
        CMMS["CMMS"]
    end
    subgraph DMZ["IT/OT DMZ (L3.5)"]
        EDGE["IoT Edge gateway (OPC UA)"]
        SHIR["ADF self-hosted IR"]
    end
    subgraph Azure["Azure / Microsoft Fabric"]
        EH["Event Hubs"]
        ES["Fabric Eventstream"]
        KQL["Eventhouse (KQL)"]
        ADF["Azure Data Factory"]
        ADLS["ADLS landing"]
        DBX["Databricks (Delta, MLflow)"]
        OL["OneLake (shortcuts + lh_gold)"]
        WH["Fabric Warehouse (gold views)"]
        PBI["Power BI (Direct Lake)"]
        RTD["Real-Time Dashboard + Activator"]
    end
    ERP["ERP (cloud)"]
    PLC --> SCADA --> EDGE --> EH --> ES --> KQL --> RTD
    MES --> SHIR
    CMMS --> SHIR
    SHIR --> ADF --> ADLS
    ERP --> ADF
    SCADA -- "hourly export" --> SHIR
    ADLS --> DBX --> OL
    OL --> WH --> SQLC["Analysts / downstream apps (T-SQL)"]
    OL --> PBI
    KQL -- "OneLake availability" --> OL
```

Databricks owns engineering and ML (Auto Loader, Delta MERGE, Feature Engineering, MLflow/UC registry);
Fabric owns real-time telemetry, serving (OneLake, Warehouse) and BI. OneLake shortcuts avoid a second copy.

## 3. Data architecture (medallion + star)

```mermaid
flowchart LR
    subgraph Bronze["Bronze (append-only, raw + lineage cols)"]
        B1["mes_production_shift"]
        B2["mes_downtime_event"]
        B3["scada_sensor_hourly"]
        B4["cmms_maintenance_work_order"]
        B5["erp_inventory_snapshot / supplier_delivery"]
    end
    subgraph Silver["Silver (typed, deduped, DQ-validated)"]
        S1["production_shift"]
        S2["downtime_event"]
        S3["sensor_hourly"]
        S4["maintenance_work_order"]
        S5["inventory_snapshot / supplier_delivery"]
        Q["quarantine_* (BLOCK failures)"]
    end
    subgraph Gold["Gold star schema"]
        FP["FactProduction"]
        FD["FactDowntime"]
        FS["FactSensorHourly"]
        FI["FactInventorySnapshot"]
        FW["FactMaintenanceWorkOrder"]
        FR["FactMachineRiskScore"]
        DIMS["DimDate, DimPlant, DimLine, DimMachine (SCD2), DimShift, DimReasonCode, DimProduct, DimMaterial, DimSupplier"]
    end
    B1 --> S1 --> FP
    B2 --> S2 --> FD
    B3 --> S3 --> FS
    B4 --> S4 --> FW
    B5 --> S5 --> FI
    S1 -.-> Q
    S2 -.-> Q
    FS --> ML["ml.machine_hourly_features"] --> FR
    DIMS --- FP
    DIMS --- FD
```

## 4. ETL / ELT architecture

```mermaid
flowchart TB
    T["Tumbling trigger, 15 min per plant"] --> L1["Lookup etl.watermark"]
    L1 --> FE["ForEach table (4 parallel)"]
    FE --> NW["Lookup MAX(last_modified) at source"]
    NW --> CP["Copy WHERE wm_old < col <= wm_new -> Parquet landing"]
    CP --> UW["Advance watermark (stored proc)"]
    UW --> J["Databricks job (hourly)"]
    J --> BR["01 Bronze: Auto Loader availableNow"]
    BR --> SV["02 Silver: cast, dedupe, DQ rules, MERGE"]
    SV --> GD["03 Gold: star schema MERGE, SCD2, reconciliation gate"]
    GD --> G{"DQ BLOCK = 0?"}
    G -- "yes" --> F["04 Features"] --> S["06 Batch scoring"]
    G -- "no" --> X["Stop: model not reframed, alert on-call"]
    S --> FP["Fabric pipeline: V-Order maintenance -> Warehouse DQ view -> Direct Lake framing"]
```

## 5. Analytics architecture

```mermaid
flowchart LR
    G["Gold Delta tables (OneLake)"] --> SM["Direct Lake semantic model + RLS"]
    G --> WV["Warehouse gold views"]
    MC["metrics/metric_definitions.yml"] -. contract tested in CI .-> SM
    MC -. contract tested in CI .-> WV
    SM --> R1["Executive Overview"]
    SM --> R2["Operational Analytics"]
    SM --> R3["Financial Analytics"]
    SM --> R4["Trend Analysis"]
    SM --> R5["Forecasting"]
    SM --> R6["AI Insights"]
    WV --> TB["Ad-hoc SQL / downstream apps"]
    KQ["Eventhouse anomalies"] --> RT["Real-Time Dashboard / Activator alerts"]
    MLF["MLflow champion model"] --> SC["gold.fact_machine_risk_score"] --> SM
    SM --> LLM["Shift-summary fact pack -> LLM (optional, grounded)"]
```

## 6. Security architecture

```mermaid
flowchart TB
    subgraph L0_2["Purdue L0-L2: control"]
        P["PLCs, drives, HMIs"]
    end
    subgraph L3["Purdue L3: site operations"]
        H["Historian / SCADA"]
        M["MES / CMMS SQL"]
    end
    subgraph L35["L3.5 IT/OT DMZ"]
        E["IoT Edge (OPC UA client, outbound only)"]
        S["Self-hosted IR (outbound 443 only)"]
    end
    subgraph Cloud["Azure tenant"]
        PE["Private endpoints: Event Hubs, ADLS, Key Vault"]
        KV["Key Vault (CMK, SQL reader secret)"]
        ID["Entra ID: groups, PIM, conditional access"]
        UC["Unity Catalog grants"]
        FW["Fabric workspace roles + OneLake security"]
        RLS["Semantic model RLS by plant"]
        PV["Purview: classification + lineage"]
    end
    P --> H
    H --> E
    M --> S
    E -- "TLS, device cert" --> PE
    S -- "TLS" --> PE
    PE --> UC
    KV --> S
    ID --> UC
    ID --> FW
    FW --> RLS
    UC --> PV
    FW --> PV
```

No inbound connection from IT or cloud into levels 0-3; nothing in the cloud can write back to control systems
(analytics is read-only by design - see [`../docs/security.md`](../docs/security.md)).
