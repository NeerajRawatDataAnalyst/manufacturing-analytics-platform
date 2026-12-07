-- =====================================================================================
-- Gold star schema - Manufacturing Analytics Platform
-- Dialect: ANSI / DuckDB (runs locally via python/run_sql.py).
-- Fabric Warehouse T-SQL equivalents of the gold views live in fabric/warehouse/.
-- Keys: natural business keys (plant_id, line_id, machine_id ...) + integer date_key (yyyymmdd).
--       In Fabric, the same tables are Delta tables in the Gold Lakehouse; surrogate keys are
--       only introduced where SCD2 history is required (DimMachine - see docs/data-governance.md).
-- Grain is stated on every fact. All KPIs are computed as ratios of SUMS at query time.
-- =====================================================================================

CREATE TABLE DimDate (
    date_key        INTEGER PRIMARY KEY,      -- yyyymmdd
    calendar_date   DATE NOT NULL,
    year            SMALLINT NOT NULL,
    quarter         SMALLINT NOT NULL,
    month           SMALLINT NOT NULL,
    month_name      VARCHAR NOT NULL,
    iso_week        SMALLINT NOT NULL,
    day_of_week     SMALLINT NOT NULL,        -- 1 = Monday (ISO)
    is_weekend      BOOLEAN NOT NULL
);

CREATE TABLE DimPlant (
    plant_id        VARCHAR PRIMARY KEY,
    plant_name      VARCHAR NOT NULL,
    region          VARCHAR NOT NULL,
    shift_pattern   VARCHAR NOT NULL
);

CREATE TABLE DimLine (
    line_id                 VARCHAR PRIMARY KEY,
    plant_id                VARCHAR NOT NULL REFERENCES DimPlant(plant_id),
    line_name               VARCHAR NOT NULL,
    downtime_cost_per_hour  DECIMAL(10,2) NOT NULL   -- lost contribution per hour of line stop (finance-owned)
);

CREATE TABLE DimMachine (
    machine_id          VARCHAR PRIMARY KEY,
    line_id             VARCHAR NOT NULL REFERENCES DimLine(line_id),
    plant_id            VARCHAR NOT NULL REFERENCES DimPlant(plant_id),
    machine_name        VARCHAR NOT NULL,
    machine_type        VARCHAR NOT NULL,
    criticality         VARCHAR(1) NOT NULL,      -- A/B/C asset criticality (drives PM strategy)
    install_year        SMALLINT,
    base_ideal_ct_sec   DECIMAL(9,2) NOT NULL     -- nameplate ideal cycle time for the reference product
);

CREATE TABLE DimShift (
    shift_code          VARCHAR(1) PRIMARY KEY,
    shift_name          VARCHAR NOT NULL,
    start_time          VARCHAR(5) NOT NULL,
    end_time            VARCHAR(5) NOT NULL,
    crosses_midnight    SMALLINT NOT NULL         -- C shift belongs to the production date it STARTS on
);

CREATE TABLE DimProduct (
    product_code    VARCHAR PRIMARY KEY,
    plant_id        VARCHAR NOT NULL REFERENCES DimPlant(plant_id),
    product_name    VARCHAR NOT NULL,
    ct_multiplier   DECIMAL(6,3) NOT NULL,
    standard_cost   DECIMAL(12,4) NOT NULL
);

-- Reason-code hierarchy: Level1 Planned/Unplanned > Level2 category > Level3 reason.
-- oee_treatment makes the OEE policy DATA, not code: EXCLUDED codes reduce planned production time,
-- AVAILABILITY codes are availability losses. Changing PM from EXCLUDED to AVAILABILITY is a governed decision.
CREATE TABLE DimReasonCode (
    reason_code                 VARCHAR PRIMARY KEY,
    level1_planned_unplanned    VARCHAR NOT NULL,
    level2_category             VARCHAR NOT NULL,
    level3_reason               VARCHAR NOT NULL,
    oee_treatment               VARCHAR NOT NULL CHECK (oee_treatment IN ('EXCLUDED', 'AVAILABILITY')),
    six_big_loss                VARCHAR NOT NULL,   -- modern naming: Unplanned Stops / Planned Stops / ...
    traditional_loss            VARCHAR NOT NULL,   -- Nakajima naming: Breakdowns / Setup & Adjustments / ...
    is_equipment_failure        SMALLINT NOT NULL   -- 1 = counts toward MTBF
);

CREATE TABLE DimMaterial (
    material_id     VARCHAR PRIMARY KEY,
    plant_id        VARCHAR NOT NULL REFERENCES DimPlant(plant_id),
    material_desc   VARCHAR NOT NULL,
    uom             VARCHAR NOT NULL,
    supplier_id     VARCHAR NOT NULL,
    qty_per_unit    DECIMAL(12,4) NOT NULL,
    unit_cost       DECIMAL(12,4) NOT NULL,
    safety_days     SMALLINT NOT NULL
);

CREATE TABLE DimSupplier (
    supplier_id                 VARCHAR PRIMARY KEY,
    supplier_name               VARCHAR NOT NULL,
    contract_lead_time_days     SMALLINT NOT NULL
);

-- Grain: one row per machine x production date x shift (MES shift report).
CREATE TABLE FactProduction (
    date_key                    INTEGER NOT NULL REFERENCES DimDate(date_key),
    shift_code                  VARCHAR(1) NOT NULL REFERENCES DimShift(shift_code),
    plant_id                    VARCHAR NOT NULL REFERENCES DimPlant(plant_id),
    line_id                     VARCHAR NOT NULL REFERENCES DimLine(line_id),
    machine_id                  VARCHAR NOT NULL REFERENCES DimMachine(machine_id),
    product_code                VARCHAR NOT NULL REFERENCES DimProduct(product_code),
    shift_minutes               DECIMAL(7,1) NOT NULL,
    break_minutes               DECIMAL(7,1) NOT NULL,
    planned_maint_minutes       DECIMAL(7,1) NOT NULL,
    planned_production_minutes  DECIMAL(7,1) NOT NULL,
    unplanned_stop_minutes      DECIMAL(7,1) NOT NULL,
    run_minutes                 DECIMAL(7,1) NOT NULL,
    ideal_cycle_time_sec        DECIMAL(9,2) NOT NULL,
    total_count                 INTEGER NOT NULL,
    good_count                  INTEGER NOT NULL,
    scrap_count                 INTEGER NOT NULL,
    planned_qty                 INTEGER NOT NULL,
    changeover_flag             SMALLINT NOT NULL,
    -- additive time measures persisted in gold so BI tools never re-derive them differently
    ideal_run_minutes           DOUBLE NOT NULL,   -- total_count * ideal CT / 60
    fully_productive_minutes    DOUBLE NOT NULL,   -- good_count  * ideal CT / 60
    PRIMARY KEY (machine_id, date_key, shift_code)
);

-- Grain: one row per stop event segment (events crossing a shift boundary are split per shift).
CREATE TABLE FactDowntime (
    downtime_id         VARCHAR PRIMARY KEY,
    event_id            VARCHAR NOT NULL,           -- groups segments of one physical stop
    segment_no          SMALLINT NOT NULL,
    date_key            INTEGER NOT NULL REFERENCES DimDate(date_key),
    shift_code          VARCHAR(1) NOT NULL REFERENCES DimShift(shift_code),
    plant_id            VARCHAR NOT NULL,
    line_id             VARCHAR NOT NULL,
    machine_id          VARCHAR NOT NULL REFERENCES DimMachine(machine_id),
    reason_code         VARCHAR NOT NULL REFERENCES DimReasonCode(reason_code),
    start_ts            TIMESTAMP NOT NULL,
    end_ts              TIMESTAMP NOT NULL,
    duration_minutes    DECIMAL(7,1) NOT NULL,
    wo_id               VARCHAR                      -- CMMS work order for equipment failures
);

-- Grain: one row per machine x hour (SCADA/historian, downsampled in Real-Time Intelligence).
CREATE TABLE FactSensorHourly (
    reading_ts          TIMESTAMP NOT NULL,
    date_key            INTEGER NOT NULL,
    machine_id          VARCHAR NOT NULL REFERENCES DimMachine(machine_id),
    machine_state       VARCHAR NOT NULL,            -- RUNNING / IDLE / PLANNED_MAINT / DOWN
    vibration_mm_s      REAL,
    temperature_c       REAL,
    pressure_bar        REAL,
    motor_current_a     REAL,
    PRIMARY KEY (machine_id, reading_ts)
);

-- Grain: one row per plant x material x day (ERP end-of-day snapshot). SEMI-ADDITIVE over time.
CREATE TABLE FactInventorySnapshot (
    date_key            INTEGER NOT NULL REFERENCES DimDate(date_key),
    plant_id            VARCHAR NOT NULL,
    material_id         VARCHAR NOT NULL REFERENCES DimMaterial(material_id),
    on_hand_qty         DOUBLE NOT NULL,
    on_order_qty        DOUBLE NOT NULL,
    received_qty        DOUBLE NOT NULL,
    consumed_qty        DOUBLE NOT NULL,
    safety_stock_qty    DOUBLE NOT NULL,
    reorder_point_qty   DOUBLE NOT NULL,
    unit_cost           DECIMAL(12,4) NOT NULL,
    below_safety_flag   SMALLINT NOT NULL,
    PRIMARY KEY (material_id, date_key)
);

-- Grain: one row per purchase order line (ERP). Open POs have NULL delivered_date.
CREATE TABLE FactSupplierDelivery (
    po_id               VARCHAR PRIMARY KEY,
    supplier_id         VARCHAR NOT NULL REFERENCES DimSupplier(supplier_id),
    material_id         VARCHAR NOT NULL REFERENCES DimMaterial(material_id),
    plant_id            VARCHAR NOT NULL,
    order_date          DATE NOT NULL,
    promised_date       DATE NOT NULL,
    delivered_date      DATE,
    qty_ordered         DOUBLE NOT NULL,
    qty_received        DOUBLE,
    unit_cost           DECIMAL(12,4) NOT NULL,
    status              VARCHAR NOT NULL,
    on_time_flag        SMALLINT,
    in_full_flag        SMALLINT
);

-- Grain: one row per CMMS work order.
CREATE TABLE FactMaintenanceWorkOrder (
    wo_id               VARCHAR PRIMARY KEY,
    machine_id          VARCHAR NOT NULL REFERENCES DimMachine(machine_id),
    plant_id            VARCHAR NOT NULL,
    wo_type             VARCHAR NOT NULL,            -- CORRECTIVE / PREVENTIVE
    priority            VARCHAR NOT NULL,
    failure_mode        VARCHAR,
    reason_code         VARCHAR NOT NULL,
    reported_ts         TIMESTAMP NOT NULL,
    work_start_ts       TIMESTAMP NOT NULL,
    completed_ts        TIMESTAMP NOT NULL,
    downtime_minutes    DOUBLE NOT NULL,
    labor_hours         DOUBLE NOT NULL,
    parts_cost          DECIMAL(12,2) NOT NULL,
    finding             VARCHAR NOT NULL,
    status              VARCHAR NOT NULL
);
