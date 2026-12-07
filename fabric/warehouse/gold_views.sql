-- =====================================================================================
-- Fabric Warehouse (wh_manufacturing) - T-SQL gold views over the Gold Lakehouse tables.
-- Cross-database query: lh_gold.dbo.<table> is the Gold Lakehouse SQL analytics endpoint.
-- Consumers: Tableau (plant floor, via TDS/SQL endpoint), ad-hoc SQL, reconciliation jobs.
-- Power BI uses Direct Lake on the same Delta tables, with identical definitions in DAX.
-- Rule: ratio of SUMS; never AVG() of a percentage.
-- =====================================================================================

CREATE SCHEMA gold;
GO

CREATE OR ALTER VIEW gold.vw_oee_machine_shift AS
SELECT  f.date_key, f.shift_code, f.plant_id, f.line_id, f.machine_id,
        SUM(f.planned_production_minutes)  AS planned_production_minutes,
        SUM(f.run_minutes)                 AS run_minutes,
        SUM(f.ideal_run_minutes)           AS ideal_run_minutes,
        SUM(f.fully_productive_minutes)    AS fully_productive_minutes,
        SUM(f.total_count)                 AS total_count,
        SUM(f.good_count)                  AS good_count,
        SUM(f.scrap_count)                 AS scrap_count,
        SUM(f.planned_qty)                 AS planned_qty,
        SUM(CASE WHEN f.good_count < f.planned_qty THEN f.good_count ELSE f.planned_qty END) AS adherent_qty,
        CAST(SUM(f.run_minutes) AS FLOAT)              / NULLIF(SUM(f.planned_production_minutes), 0) AS availability,
        CAST(SUM(f.ideal_run_minutes) AS FLOAT)        / NULLIF(SUM(f.run_minutes), 0)                AS performance,
        CAST(SUM(f.fully_productive_minutes) AS FLOAT) / NULLIF(SUM(f.ideal_run_minutes), 0)          AS quality,
        CAST(SUM(f.fully_productive_minutes) AS FLOAT) / NULLIF(SUM(f.planned_production_minutes), 0) AS oee
FROM    lh_gold.dbo.fact_production AS f
GROUP BY f.date_key, f.shift_code, f.plant_id, f.line_id, f.machine_id;
GO

-- Line x day OEE re-aggregated from minutes (what Tableau plant-floor trend views read)
CREATE OR ALTER VIEW gold.vw_oee_line_daily AS
SELECT  d.calendar_date, f.plant_id, f.line_id,
        SUM(f.planned_production_minutes) AS planned_production_minutes,
        SUM(f.run_minutes)                AS run_minutes,
        SUM(f.ideal_run_minutes)          AS ideal_run_minutes,
        SUM(f.fully_productive_minutes)   AS fully_productive_minutes,
        CAST(SUM(f.fully_productive_minutes) AS FLOAT) / NULLIF(SUM(f.planned_production_minutes), 0) AS oee
FROM    lh_gold.dbo.fact_production AS f
JOIN    lh_gold.dbo.dim_date AS d ON d.date_key = f.date_key
GROUP BY d.calendar_date, f.plant_id, f.line_id;
GO

CREATE OR ALTER VIEW gold.vw_downtime_pareto AS
WITH x AS (
    SELECT  r.level2_category, r.level3_reason, r.reason_code, r.six_big_loss,
            SUM(dt.duration_minutes)     AS downtime_minutes,
            COUNT(DISTINCT dt.event_id)  AS events
    FROM    lh_gold.dbo.fact_downtime AS dt
    JOIN    lh_gold.dbo.dim_reason_code AS r ON r.reason_code = dt.reason_code
    WHERE   r.oee_treatment = 'AVAILABILITY'
    GROUP BY r.level2_category, r.level3_reason, r.reason_code, r.six_big_loss
)
SELECT  x.*,
        x.downtime_minutes / SUM(x.downtime_minutes) OVER () AS share,
        SUM(x.downtime_minutes) OVER (ORDER BY x.downtime_minutes DESC, x.reason_code
                                      ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)
            / SUM(x.downtime_minutes) OVER () AS cumulative_share
FROM    x;
GO

CREATE OR ALTER VIEW gold.vw_reliability_machine AS
WITH run AS (
    SELECT machine_id, SUM(run_minutes) AS run_minutes FROM lh_gold.dbo.fact_production GROUP BY machine_id
), wo AS (
    SELECT machine_id, COUNT(*) AS failures, SUM(downtime_minutes) AS repair_minutes
    FROM   lh_gold.dbo.fact_maintenance_work_order
    WHERE  wo_type = 'CORRECTIVE'
    GROUP BY machine_id
)
SELECT  m.machine_id, m.plant_id, m.line_id, m.machine_type, m.criticality,
        run.run_minutes, COALESCE(wo.failures, 0) AS failures, COALESCE(wo.repair_minutes, 0) AS repair_minutes,
        run.run_minutes / 60.0 / NULLIF(wo.failures, 0)   AS mtbf_hours,
        wo.repair_minutes / 60.0 / NULLIF(wo.failures, 0) AS mttr_hours
FROM    lh_gold.dbo.dim_machine AS m
LEFT JOIN run ON run.machine_id = m.machine_id
LEFT JOIN wo  ON wo.machine_id  = m.machine_id;
GO

CREATE OR ALTER VIEW gold.vw_cost_of_losses_monthly AS
WITH dt AS (
    SELECT  d.[year], d.[month], x.plant_id,
            SUM(x.duration_minutes / 60.0 * l.downtime_cost_per_hour) AS downtime_cost
    FROM    lh_gold.dbo.fact_downtime AS x
    JOIN    lh_gold.dbo.dim_reason_code AS r ON r.reason_code = x.reason_code AND r.oee_treatment = 'AVAILABILITY'
    JOIN    lh_gold.dbo.dim_line AS l ON l.line_id = x.line_id
    JOIN    lh_gold.dbo.dim_date AS d ON d.date_key = x.date_key
    GROUP BY d.[year], d.[month], x.plant_id
), sc AS (
    SELECT  d.[year], d.[month], f.plant_id, SUM(f.scrap_count * p.standard_cost) AS scrap_cost
    FROM    lh_gold.dbo.fact_production AS f
    JOIN    lh_gold.dbo.dim_product AS p ON p.product_code = f.product_code
    JOIN    lh_gold.dbo.dim_date AS d ON d.date_key = f.date_key
    GROUP BY d.[year], d.[month], f.plant_id
)
SELECT  COALESCE(dt.[year], sc.[year]) AS [year], COALESCE(dt.[month], sc.[month]) AS [month],
        COALESCE(dt.plant_id, sc.plant_id) AS plant_id,
        COALESCE(dt.downtime_cost, 0) AS downtime_cost, COALESCE(sc.scrap_cost, 0) AS scrap_cost
FROM    dt FULL OUTER JOIN sc ON dt.[year] = sc.[year] AND dt.[month] = sc.[month] AND dt.plant_id = sc.plant_id;
GO

CREATE OR ALTER VIEW gold.vw_inventory_days_of_supply AS
WITH last_day AS (
    SELECT MAX(d.calendar_date) AS last_date
    FROM lh_gold.dbo.fact_inventory_snapshot AS i JOIN lh_gold.dbo.dim_date AS d ON d.date_key = i.date_key
), usage28 AS (
    SELECT  i.plant_id, i.material_id, SUM(i.consumed_qty) / 28.0 AS avg_daily_usage
    FROM    lh_gold.dbo.fact_inventory_snapshot AS i
    JOIN    lh_gold.dbo.dim_date AS d ON d.date_key = i.date_key
    CROSS JOIN last_day
    WHERE   d.calendar_date > DATEADD(DAY, -28, last_day.last_date)
    GROUP BY i.plant_id, i.material_id
)
SELECT  i.plant_id, i.material_id, i.on_hand_qty, u.avg_daily_usage,
        i.on_hand_qty / NULLIF(u.avg_daily_usage, 0) AS days_of_supply,
        i.on_hand_qty * i.unit_cost AS on_hand_value,
        u.avg_daily_usage * i.unit_cost AS avg_daily_usage_value
FROM    lh_gold.dbo.fact_inventory_snapshot AS i
JOIN    lh_gold.dbo.dim_date AS d ON d.date_key = i.date_key
JOIN    usage28 AS u ON u.plant_id = i.plant_id AND u.material_id = i.material_id
CROSS JOIN last_day
WHERE   d.calendar_date = last_day.last_date;
GO

CREATE OR ALTER VIEW gold.vw_supplier_otif AS
SELECT  s.supplier_id, s.supplier_name, COUNT(*) AS received_pos,
        AVG(CAST(f.on_time_flag AS FLOAT)) AS on_time_rate,
        AVG(CAST(f.in_full_flag AS FLOAT)) AS in_full_rate,
        AVG(CASE WHEN f.on_time_flag = 1 AND f.in_full_flag = 1 THEN 1.0 ELSE 0.0 END) AS otif_rate,
        AVG(CAST(DATEDIFF(DAY, f.promised_date, f.delivered_date) AS FLOAT)) AS avg_days_late
FROM    lh_gold.dbo.fact_supplier_delivery AS f
JOIN    lh_gold.dbo.dim_supplier AS s ON s.supplier_id = f.supplier_id
WHERE   f.status = 'RECEIVED'
GROUP BY s.supplier_id, s.supplier_name;
GO

-- DQ gate read by fabric/pipelines/pl_gold_refresh.json before the Direct Lake model is reframed.
-- Each branch is a BLOCK rule from sql/05_data_quality_checks.sql; 0 rows = safe to publish.
CREATE OR ALTER VIEW gold.vw_dq_block_failures AS
SELECT 'good_le_total' AS rule_name, COUNT(*) AS failed_rows
FROM   lh_gold.dbo.fact_production WHERE good_count > total_count
HAVING COUNT(*) > 0
UNION ALL
SELECT 'run_le_planned_production', COUNT(*)
FROM   lh_gold.dbo.fact_production WHERE run_minutes > planned_production_minutes + 0.01
HAVING COUNT(*) > 0
UNION ALL
SELECT 'downtime_reason_code_known', COUNT(*)
FROM   lh_gold.dbo.fact_downtime AS dt
LEFT JOIN lh_gold.dbo.dim_reason_code AS r ON r.reason_code = dt.reason_code
WHERE  r.reason_code IS NULL
HAVING COUNT(*) > 0
UNION ALL
SELECT 'inventory_non_negative', COUNT(*)
FROM   lh_gold.dbo.fact_inventory_snapshot WHERE on_hand_qty < 0
HAVING COUNT(*) > 0;
GO

-- Tableau / reconciliation helper: plant x month KPI snapshot with additive columns exposed
CREATE OR ALTER VIEW gold.vw_kpi_plant_monthly AS
SELECT  d.[year], d.[month], f.plant_id,
        SUM(f.planned_production_minutes) AS planned_production_minutes,
        SUM(f.run_minutes)                AS run_minutes,
        SUM(f.ideal_run_minutes)          AS ideal_run_minutes,
        SUM(f.fully_productive_minutes)   AS fully_productive_minutes,
        SUM(f.good_count)                 AS good_count,
        SUM(f.scrap_count)                AS scrap_count,
        CAST(SUM(f.fully_productive_minutes) AS FLOAT) / NULLIF(SUM(f.planned_production_minutes), 0) AS oee
FROM    lh_gold.dbo.fact_production AS f
JOIN    lh_gold.dbo.dim_date AS d ON d.date_key = f.date_key
GROUP BY d.[year], d.[month], f.plant_id;
GO
