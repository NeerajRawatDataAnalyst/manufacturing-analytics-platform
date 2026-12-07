-- =====================================================================================
-- Data-quality checks. Each "-- check:" returns ONE row: failed_rows (0 = pass).
-- Severity: BLOCK = stop the gold publish; WARN = publish + alert data steward.
-- The same rules run as Delta Live Tables / notebook expectations in databricks/02_silver_conform.py.
-- =====================================================================================

-- check: production_pk_unique | BLOCK
SELECT COUNT(*) AS failed_rows FROM (
  SELECT machine_id, date_key, shift_code FROM FactProduction GROUP BY ALL HAVING COUNT(*) > 1);

-- check: good_le_total | BLOCK
SELECT COUNT(*) AS failed_rows FROM FactProduction WHERE good_count > total_count OR good_count < 0;

-- check: scrap_plus_good_eq_total | BLOCK
SELECT COUNT(*) AS failed_rows FROM FactProduction WHERE good_count + scrap_count <> total_count;

-- check: run_le_planned_production | BLOCK
SELECT COUNT(*) AS failed_rows FROM FactProduction WHERE run_minutes > planned_production_minutes + 0.05;

-- check: time_balance_shift | BLOCK  (shift = break + PM + unplanned + run)
SELECT COUNT(*) AS failed_rows FROM FactProduction
WHERE ABS(shift_minutes - break_minutes - planned_maint_minutes - unplanned_stop_minutes - run_minutes) > 0.15;

-- check: performance_le_100pct | WARN  (ideal CT master data wrong or double counting)
SELECT COUNT(*) AS failed_rows FROM FactProduction WHERE ideal_run_minutes > run_minutes * 1.02 AND run_minutes > 0;

-- check: ideal_ct_positive | BLOCK
SELECT COUNT(*) AS failed_rows FROM FactProduction WHERE ideal_cycle_time_sec <= 0;

-- check: mes_unplanned_reconciles_to_events | BLOCK  (MES shift report vs. downtime event log)
SELECT COUNT(*) AS failed_rows FROM (
  SELECT f.machine_id, f.date_key, f.shift_code, f.unplanned_stop_minutes,
         SUM(CASE WHEN r.oee_treatment = 'AVAILABILITY' THEN dt.duration_minutes ELSE 0 END) AS event_minutes
  FROM FactProduction f
  LEFT JOIN FactDowntime dt ON dt.machine_id = f.machine_id AND dt.date_key = f.date_key AND dt.shift_code = f.shift_code
  LEFT JOIN DimReasonCode r ON r.reason_code = dt.reason_code
  GROUP BY f.machine_id, f.date_key, f.shift_code, f.unplanned_stop_minutes
  HAVING ABS(f.unplanned_stop_minutes - event_minutes) > 0.5);

-- check: downtime_reason_code_known | BLOCK  (orphan reason codes break the Pareto)
SELECT COUNT(*) AS failed_rows FROM FactDowntime dt LEFT JOIN DimReasonCode r USING (reason_code) WHERE r.reason_code IS NULL;

-- check: downtime_end_after_start | BLOCK
SELECT COUNT(*) AS failed_rows FROM FactDowntime WHERE end_ts < start_ts OR duration_minutes <= 0;

-- check: failure_events_have_work_order | WARN  (MES <-> CMMS linkage)
SELECT COUNT(*) AS failed_rows FROM FactDowntime dt JOIN DimReasonCode r USING (reason_code)
WHERE r.is_equipment_failure = 1 AND dt.wo_id IS NULL;

-- check: sensor_null_rate_lt_1pct | WARN
SELECT CASE WHEN AVG(CASE WHEN vibration_mm_s IS NULL THEN 1.0 ELSE 0 END) > 0.01 THEN 1 ELSE 0 END AS failed_rows
FROM FactSensorHourly;

-- check: sensor_hour_completeness | WARN  (every machine reports every hour)
SELECT COUNT(*) AS failed_rows FROM (
  SELECT machine_id FROM FactSensorHourly GROUP BY machine_id HAVING COUNT(*) <> 8760);

-- check: sensor_physical_range | WARN  (negative or implausible readings)
SELECT COUNT(*) AS failed_rows FROM FactSensorHourly
WHERE vibration_mm_s < 0 OR vibration_mm_s > 50 OR temperature_c < -20 OR temperature_c > 150 OR motor_current_a < 0;

-- check: inventory_non_negative | BLOCK
SELECT COUNT(*) AS failed_rows FROM FactInventorySnapshot WHERE on_hand_qty < 0 OR on_order_qty < 0;

-- check: inventory_snapshot_complete | WARN  (one snapshot per material per day)
SELECT COUNT(*) AS failed_rows FROM (
  SELECT material_id FROM FactInventorySnapshot GROUP BY material_id HAVING COUNT(DISTINCT date_key) <> 365);

-- check: delivery_dates_consistent | BLOCK
SELECT COUNT(*) AS failed_rows FROM FactSupplierDelivery
WHERE (status = 'RECEIVED' AND (delivered_date IS NULL OR delivered_date < order_date))
   OR (status = 'OPEN' AND delivered_date IS NOT NULL);

-- check: wo_completed_after_reported | BLOCK
SELECT COUNT(*) AS failed_rows FROM FactMaintenanceWorkOrder WHERE completed_ts < work_start_ts OR work_start_ts < reported_ts;
