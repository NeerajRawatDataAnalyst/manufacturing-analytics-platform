-- =====================================================================================
-- Gold KPI views (DuckDB dialect; T-SQL twins in fabric/warehouse/gold_views.sql).
-- These views ARE the shared metric layer consumed by Tableau (plant floor) and used as the
-- reconciliation reference for the Power BI semantic model. Rule: ratio of sums, never avg of %.
-- =====================================================================================

-- OEE at machine x day x shift (base grain, additive minutes exposed so consumers can re-aggregate)
CREATE OR REPLACE VIEW vw_oee_machine_shift AS
SELECT f.date_key, f.shift_code, f.plant_id, f.line_id, f.machine_id,
       SUM(f.planned_production_minutes)            AS planned_production_minutes,
       SUM(f.run_minutes)                           AS run_minutes,
       SUM(f.ideal_run_minutes)                     AS ideal_run_minutes,
       SUM(f.fully_productive_minutes)              AS fully_productive_minutes,
       SUM(f.total_count)                           AS total_count,
       SUM(f.good_count)                            AS good_count,
       SUM(f.run_minutes) / NULLIF(SUM(f.planned_production_minutes), 0)                AS availability,
       SUM(f.ideal_run_minutes) / NULLIF(SUM(f.run_minutes), 0)                         AS performance,
       SUM(f.fully_productive_minutes) / NULLIF(SUM(f.ideal_run_minutes), 0)            AS quality,
       SUM(f.fully_productive_minutes) / NULLIF(SUM(f.planned_production_minutes), 0)   AS oee
FROM FactProduction f
GROUP BY ALL;

-- OEE by line x day (re-aggregated from minutes, not from machine percentages)
CREATE OR REPLACE VIEW vw_oee_line_daily AS
SELECT d.calendar_date, f.plant_id, f.line_id,
       SUM(f.planned_production_minutes) AS planned_production_minutes,
       SUM(f.run_minutes) / NULLIF(SUM(f.planned_production_minutes), 0)              AS availability,
       SUM(f.ideal_run_minutes) / NULLIF(SUM(f.run_minutes), 0)                       AS performance,
       SUM(f.fully_productive_minutes) / NULLIF(SUM(f.ideal_run_minutes), 0)          AS quality,
       SUM(f.fully_productive_minutes) / NULLIF(SUM(f.planned_production_minutes), 0) AS oee
FROM FactProduction f
JOIN DimDate d ON d.date_key = f.date_key
GROUP BY ALL;

-- Availability-loss Pareto by reason-code hierarchy
CREATE OR REPLACE VIEW vw_downtime_pareto AS
WITH x AS (
    SELECT r.level2_category, r.level3_reason, r.reason_code, r.six_big_loss,
           SUM(dt.duration_minutes) AS downtime_minutes,
           COUNT(DISTINCT dt.event_id) AS events
    FROM FactDowntime dt
    JOIN DimReasonCode r ON r.reason_code = dt.reason_code
    WHERE r.oee_treatment = 'AVAILABILITY'
    GROUP BY ALL
)
SELECT *,
       downtime_minutes / SUM(downtime_minutes) OVER ()                                         AS share,
       SUM(downtime_minutes) OVER (ORDER BY downtime_minutes DESC, reason_code
                                   ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)
           / SUM(downtime_minutes) OVER ()                                                      AS cumulative_share
FROM x;

-- MTBF / MTTR by machine: MES run time + CMMS corrective work orders
CREATE OR REPLACE VIEW vw_reliability_machine AS
WITH run AS (SELECT machine_id, SUM(run_minutes) AS run_minutes FROM FactProduction GROUP BY machine_id),
     wo  AS (SELECT machine_id, COUNT(*) AS failures, SUM(downtime_minutes) AS repair_minutes
             FROM FactMaintenanceWorkOrder WHERE wo_type = 'CORRECTIVE' GROUP BY machine_id)
SELECT m.machine_id, m.plant_id, m.line_id, m.machine_type, m.criticality,
       run.run_minutes, COALESCE(wo.failures, 0) AS failures, COALESCE(wo.repair_minutes, 0) AS repair_minutes,
       run.run_minutes / 60.0 / NULLIF(wo.failures, 0)  AS mtbf_hours,
       wo.repair_minutes / 60.0 / NULLIF(wo.failures, 0) AS mttr_hours
FROM DimMachine m
LEFT JOIN run ON run.machine_id = m.machine_id
LEFT JOIN wo  ON wo.machine_id  = m.machine_id;

-- Cost of poor performance: downtime cost (line contribution rate) + scrap cost (standard cost)
CREATE OR REPLACE VIEW vw_cost_of_losses_monthly AS
WITH dt AS (
    SELECT d.year, d.month, x.plant_id, SUM(x.duration_minutes / 60.0 * l.downtime_cost_per_hour) AS downtime_cost
    FROM FactDowntime x
    JOIN DimReasonCode r ON r.reason_code = x.reason_code AND r.oee_treatment = 'AVAILABILITY'
    JOIN DimLine l ON l.line_id = x.line_id
    JOIN DimDate d ON d.date_key = x.date_key
    GROUP BY ALL
), sc AS (
    SELECT d.year, d.month, f.plant_id, SUM(f.scrap_count * p.standard_cost) AS scrap_cost
    FROM FactProduction f
    JOIN DimProduct p ON p.product_code = f.product_code
    JOIN DimDate d ON d.date_key = f.date_key
    GROUP BY ALL
)
SELECT COALESCE(dt.year, sc.year) AS year, COALESCE(dt.month, sc.month) AS month,
       COALESCE(dt.plant_id, sc.plant_id) AS plant_id,
       COALESCE(dt.downtime_cost, 0) AS downtime_cost, COALESCE(sc.scrap_cost, 0) AS scrap_cost
FROM dt FULL OUTER JOIN sc ON dt.year = sc.year AND dt.month = sc.month AND dt.plant_id = sc.plant_id;

-- Inventory days of supply (value-based so it can be summed across materials), latest snapshot
CREATE OR REPLACE VIEW vw_inventory_days_of_supply AS
WITH last_day AS (SELECT MAX(date_key) AS dk FROM FactInventorySnapshot),
usage28 AS (
    SELECT i.plant_id, i.material_id, SUM(i.consumed_qty) / 28.0 AS avg_daily_usage
    FROM FactInventorySnapshot i
    JOIN DimDate d ON d.date_key = i.date_key
    WHERE d.calendar_date > (SELECT CAST(strptime(CAST(dk AS VARCHAR), '%Y%m%d') AS DATE) FROM last_day) - INTERVAL 28 DAY
    GROUP BY ALL
)
SELECT i.plant_id, i.material_id, i.on_hand_qty, u.avg_daily_usage,
       i.on_hand_qty / NULLIF(u.avg_daily_usage, 0) AS days_of_supply,
       i.on_hand_qty * i.unit_cost AS on_hand_value
FROM FactInventorySnapshot i
JOIN usage28 u USING (plant_id, material_id)
WHERE i.date_key = (SELECT dk FROM last_day);

-- Supplier OTIF (received POs only)
CREATE OR REPLACE VIEW vw_supplier_otif AS
SELECT s.supplier_id, s.supplier_name, COUNT(*) AS received_pos,
       AVG(on_time_flag) AS on_time_rate, AVG(in_full_flag) AS in_full_rate,
       AVG(CASE WHEN on_time_flag = 1 AND in_full_flag = 1 THEN 1.0 ELSE 0.0 END) AS otif_rate,
       AVG(delivered_date - promised_date) AS avg_days_late
FROM FactSupplierDelivery f
JOIN DimSupplier s USING (supplier_id)
WHERE status = 'RECEIVED'
GROUP BY ALL;
