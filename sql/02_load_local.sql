-- Local loader (DuckDB). {{DATA_DIR}} is substituted by python/run_sql.py with the sample-data path.
-- In Fabric/Databricks the equivalent load is the silver -> gold notebook (databricks/03_gold_star_schema.py).

INSERT INTO DimDate
SELECT CAST(strftime(d, '%Y%m%d') AS INTEGER), CAST(d AS DATE), year(d), quarter(d), month(d),
       strftime(d, '%B'), weekofyear(d), isodow(d), isodow(d) IN (6, 7)
FROM (SELECT CAST(unnest(generate_series(TIMESTAMP '2025-01-01', TIMESTAMP '2025-12-31', INTERVAL 1 DAY)) AS DATE) AS d);

INSERT INTO DimPlant      SELECT * FROM read_csv_auto('{{DATA_DIR}}/dim_plant.csv', header = true);
INSERT INTO DimLine       SELECT * FROM read_csv_auto('{{DATA_DIR}}/dim_line.csv', header = true);
INSERT INTO DimMachine    SELECT * FROM read_csv_auto('{{DATA_DIR}}/dim_machine.csv', header = true);
INSERT INTO DimShift      SELECT * FROM read_csv_auto('{{DATA_DIR}}/dim_shift.csv', header = true, all_varchar = true);
INSERT INTO DimProduct    SELECT * FROM read_csv_auto('{{DATA_DIR}}/dim_product.csv', header = true);
INSERT INTO DimReasonCode SELECT * FROM read_csv_auto('{{DATA_DIR}}/dim_reason_code.csv', header = true);
INSERT INTO DimMaterial   SELECT * FROM read_csv_auto('{{DATA_DIR}}/dim_material.csv', header = true);
INSERT INTO DimSupplier   SELECT * FROM read_csv_auto('{{DATA_DIR}}/dim_supplier.csv', header = true);

INSERT INTO FactProduction
SELECT CAST(strftime(CAST(shift_date AS DATE), '%Y%m%d') AS INTEGER), shift_code, plant_id, line_id, machine_id,
       product_code, shift_minutes, break_minutes, planned_maint_minutes, planned_production_minutes,
       unplanned_stop_minutes, run_minutes, ideal_cycle_time_sec, total_count, good_count, scrap_count,
       planned_qty, changeover_flag,
       total_count * ideal_cycle_time_sec / 60.0,
       good_count  * ideal_cycle_time_sec / 60.0
FROM read_csv_auto('{{DATA_DIR}}/fact_production_shift.csv', header = true);

INSERT INTO FactDowntime
SELECT downtime_id, event_id, segment_no, CAST(strftime(CAST(shift_date AS DATE), '%Y%m%d') AS INTEGER),
       shift_code, plant_id, line_id, machine_id, reason_code, start_ts, end_ts, duration_minutes, wo_id
FROM read_csv_auto('{{DATA_DIR}}/fact_downtime_event.csv', header = true);

INSERT INTO FactSensorHourly
SELECT reading_ts, CAST(strftime(reading_ts, '%Y%m%d') AS INTEGER), machine_id, machine_state,
       vibration_mm_s, temperature_c, pressure_bar, motor_current_a
FROM read_parquet('{{DATA_DIR}}/sensor_hourly/*/*.parquet');

INSERT INTO FactInventorySnapshot
SELECT CAST(strftime(CAST(snapshot_date AS DATE), '%Y%m%d') AS INTEGER), plant_id, material_id, on_hand_qty,
       on_order_qty, received_qty, consumed_qty, safety_stock_qty, reorder_point_qty, unit_cost, below_safety_flag
FROM read_csv_auto('{{DATA_DIR}}/fact_inventory_snapshot.csv', header = true);

INSERT INTO FactSupplierDelivery
SELECT * FROM read_csv_auto('{{DATA_DIR}}/fact_supplier_delivery.csv', header = true);

INSERT INTO FactMaintenanceWorkOrder
SELECT * FROM read_csv_auto('{{DATA_DIR}}/fact_maintenance_work_order.csv', header = true);
