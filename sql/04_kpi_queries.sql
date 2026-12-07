-- Gold KPI queries (DuckDB). Each statement is preceded by a "-- name:" tag used by python/run_sql.py.

-- name: oee_by_plant
SELECT plant_id,
       ROUND(SUM(run_minutes) / SUM(planned_production_minutes), 4)              AS availability,
       ROUND(SUM(ideal_run_minutes) / SUM(run_minutes), 4)                       AS performance,
       ROUND(SUM(fully_productive_minutes) / SUM(ideal_run_minutes), 4)          AS quality,
       ROUND(SUM(fully_productive_minutes) / SUM(planned_production_minutes), 4) AS oee
FROM FactProduction GROUP BY plant_id ORDER BY plant_id;

-- name: oee_by_line_shift
SELECT line_id, shift_code,
       ROUND(SUM(fully_productive_minutes) / SUM(planned_production_minutes), 4) AS oee
FROM FactProduction GROUP BY ALL ORDER BY line_id, shift_code;

-- name: oee_anti_pattern_comparison
-- Average of machine-level OEE vs. ratio of sums, per plant. They diverge when machines differ in PPT.
SELECT plant_id,
       ROUND(AVG(oee), 4) AS avg_of_machine_oee_WRONG,
       ROUND(SUM(fully_productive_minutes) / SUM(planned_production_minutes), 4) AS oee_ratio_of_sums
FROM vw_oee_machine_shift GROUP BY plant_id ORDER BY plant_id;

-- name: six_big_losses_minutes
SELECT 'Availability: ' || r.six_big_loss AS loss, ROUND(SUM(dt.duration_minutes)) AS minutes
FROM FactDowntime dt JOIN DimReasonCode r USING (reason_code)
WHERE r.oee_treatment = 'AVAILABILITY' GROUP BY 1
UNION ALL
SELECT 'Performance: Small Stops + Slow Cycles', ROUND(SUM(run_minutes - ideal_run_minutes)) FROM FactProduction
UNION ALL
SELECT 'Quality: Production + Startup Rejects', ROUND(SUM(ideal_run_minutes - fully_productive_minutes)) FROM FactProduction
ORDER BY minutes DESC;

-- name: downtime_pareto
SELECT reason_code, level3_reason, ROUND(downtime_minutes) AS minutes, events,
       ROUND(share, 4) AS share, ROUND(cumulative_share, 4) AS cumulative_share
FROM vw_downtime_pareto ORDER BY downtime_minutes DESC;

-- name: mtbf_mttr_by_plant
SELECT plant_id, SUM(failures) AS failures,
       ROUND(SUM(run_minutes) / 60.0 / SUM(failures), 1) AS mtbf_hours,
       ROUND(SUM(repair_minutes) / 60.0 / SUM(failures), 2) AS mttr_hours
FROM vw_reliability_machine GROUP BY plant_id ORDER BY plant_id;

-- name: worst_5_machines_mtbf
SELECT machine_id, machine_type, failures, ROUND(mtbf_hours, 1) AS mtbf_hours, ROUND(mttr_hours, 2) AS mttr_hours
FROM vw_reliability_machine ORDER BY mtbf_hours ASC NULLS LAST LIMIT 5;

-- name: schedule_adherence_by_plant
SELECT plant_id, ROUND(SUM(LEAST(good_count, planned_qty)) * 1.0 / SUM(planned_qty), 4) AS schedule_adherence
FROM FactProduction GROUP BY plant_id ORDER BY plant_id;

-- name: scrap_rate_by_product
SELECT p.product_code, p.product_name, ROUND(SUM(f.scrap_count) * 1.0 / SUM(f.total_count), 4) AS scrap_rate,
       ROUND(SUM(f.scrap_count * p.standard_cost), 0) AS scrap_cost
FROM FactProduction f JOIN DimProduct p USING (product_code) GROUP BY ALL ORDER BY scrap_cost DESC;

-- name: cost_of_losses_total
SELECT plant_id, ROUND(SUM(downtime_cost)) AS downtime_cost, ROUND(SUM(scrap_cost)) AS scrap_cost
FROM vw_cost_of_losses_monthly GROUP BY plant_id ORDER BY plant_id;

-- name: inventory_days_of_supply_by_plant
SELECT plant_id, ROUND(SUM(on_hand_value), 0) AS on_hand_value,
       ROUND(SUM(on_hand_qty * m.unit_cost) / NULLIF(SUM(avg_daily_usage * m.unit_cost), 0), 1) AS days_of_supply_value_based
FROM vw_inventory_days_of_supply JOIN DimMaterial m USING (plant_id, material_id)
GROUP BY plant_id ORDER BY plant_id;

-- name: supplier_otif
SELECT supplier_id, received_pos, ROUND(on_time_rate, 3) AS on_time, ROUND(in_full_rate, 3) AS in_full,
       ROUND(otif_rate, 3) AS otif FROM vw_supplier_otif ORDER BY otif;

-- name: monthly_production_trend
SELECT d.year, d.month, SUM(f.good_count) AS good_units,
       ROUND(SUM(f.fully_productive_minutes) / SUM(f.planned_production_minutes), 4) AS oee
FROM FactProduction f JOIN DimDate d USING (date_key) GROUP BY ALL ORDER BY d.year, d.month;

-- name: sensor_hours_by_state
SELECT machine_state, COUNT(*) AS hours FROM FactSensorHourly GROUP BY 1 ORDER BY 2 DESC;
