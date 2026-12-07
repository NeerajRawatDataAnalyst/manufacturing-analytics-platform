# Databricks notebook source
# MAGIC %md
# MAGIC # 03 - Gold star schema (Direct Lake / Tableau serving layer)
# MAGIC Builds the conformed star defined in `sql/01_star_schema_ddl.sql` from Silver:
# MAGIC `FactProduction`, `FactDowntime`, `FactSensorHourly`, `FactInventorySnapshot`, `FactSupplierDelivery`,
# MAGIC `FactMaintenanceWorkOrder` + `DimDate`, `DimPlant`, `DimLine`, `DimMachine`, `DimShift`, `DimProduct`,
# MAGIC `DimReasonCode`, `DimMaterial`, `DimSupplier`. Unity Catalog stores names in lower case, so physical tables are
# MAGIC snake_case (`gold.fact_production`, `gold.dim_machine`, ...); the semantic model exposes the PascalCase names.
# MAGIC
# MAGIC Key rule: facts store **additive minutes** (`ideal_run_minutes`, `fully_productive_minutes`) so every BI tool
# MAGIC computes OEE as a ratio of sums. Percentages are never persisted at fact grain.
# MAGIC
# MAGIC Gold lives in a Unity Catalog schema whose storage is exposed to Fabric through a **OneLake shortcut**;
# MAGIC Power BI reads it in Direct Lake mode. (Databricks does not write V-Order; the Fabric `OPTIMIZE ... VORDER`
# MAGIC maintenance job in `fabric/pipelines/pl_gold_refresh.json` can be pointed at Fabric-owned copies if
# MAGIC Direct Lake transcoding cost becomes material.)

# COMMAND ----------

dbutils.widgets.text("catalog", "mfg")
dbutils.widgets.text("rebuild_days", "7")
catalog = dbutils.widgets.get("catalog")
rebuild_days = int(dbutils.widgets.get("rebuild_days"))
spark.sql(f"CREATE SCHEMA IF NOT EXISTS {catalog}.gold")

# COMMAND ----------

from delta.tables import DeltaTable
from pyspark.sql import DataFrame
from pyspark.sql import functions as F

S = lambda t: spark.table(f"{catalog}.silver.{t}")  # noqa: E731
date_key = lambda c: F.date_format(F.col(c), "yyyyMMdd").cast("int")  # noqa: E731


def merge_window(df: DataFrame, table: str, keys: list[str], date_col: str | None = None) -> None:
    """Idempotent MERGE. For facts, only the trailing `rebuild_days` window is reprocessed (late MES corrections)."""
    target = f"{catalog}.gold.{table}"
    if not spark.catalog.tableExists(target):
        df.write.format("delta").option("delta.enableChangeDataFeed", "true").saveAsTable(target)
        return
    cond = " AND ".join(f"t.{k} = s.{k}" for k in keys)
    (DeltaTable.forName(spark, target).alias("t").merge(df.alias("s"), cond)
        .whenMatchedUpdateAll().whenNotMatchedInsertAll().execute())


cutoff = F.date_sub(F.current_date(), rebuild_days)

# COMMAND ----------

# MAGIC %md ## Dimensions

# COMMAND ----------

dim_date = (spark.sql("SELECT explode(sequence(DATE'2024-01-01', DATE'2027-12-31', INTERVAL 1 DAY)) AS calendar_date")
            .select(date_key("calendar_date").alias("date_key"), "calendar_date",
                    F.year("calendar_date").alias("year"), F.quarter("calendar_date").alias("quarter"),
                    F.month("calendar_date").alias("month"), F.date_format("calendar_date", "MMMM").alias("month_name"),
                    F.weekofyear("calendar_date").alias("iso_week"),
                    ((F.dayofweek("calendar_date") + 5) % 7 + 1).alias("iso_day_of_week"),
                    F.dayofweek("calendar_date").isin(1, 7).alias("is_weekend")))
dim_date.write.format("delta").mode("overwrite").saveAsTable(f"{catalog}.gold.dim_date")

for silver, gold, key in [("dim_plant", "dim_plant", "plant_id"), ("dim_line", "dim_line", "line_id"),
                          ("dim_shift", "dim_shift", "shift_code"), ("dim_product", "dim_product", "product_code"),
                          ("dim_reason_code", "dim_reason_code", "reason_code"), ("dim_material", "dim_material", "material_id"),
                          ("dim_supplier", "dim_supplier", "supplier_id")]:
    merge_window(S(silver).drop("_ingest_ts", "_source_file", "_source_system"), gold, [key])

# DimMachine is SCD2: ideal cycle time and criticality changes must not rewrite history (OEE restatement).
machine_src = S("dim_machine").select("machine_id", "line_id", "plant_id", "machine_name", "machine_type",
                                     "criticality", "install_year", "base_ideal_ct_sec")
tgt = f"{catalog}.gold.dim_machine"
if not spark.catalog.tableExists(tgt):
    (machine_src.withColumn("valid_from", F.lit("1900-01-01").cast("date")).withColumn("valid_to", F.lit(None).cast("date"))
     .withColumn("is_current", F.lit(True)).write.format("delta").saveAsTable(tgt))
else:
    changed = (machine_src.alias("s").join(spark.table(tgt).where("is_current").alias("t"), "machine_id")
               .where("s.criticality <> t.criticality OR s.base_ideal_ct_sec <> t.base_ideal_ct_sec OR s.line_id <> t.line_id")
               .select("s.*"))
    staged = (changed.withColumn("merge_key", F.lit(None).cast("string"))
              .unionByName(machine_src.withColumn("merge_key", F.col("machine_id"))))
    (DeltaTable.forName(spark, tgt).alias("t")
        .merge(staged.alias("s"), "t.machine_id = s.merge_key AND t.is_current")
        .whenMatchedUpdate(
            condition="s.criticality <> t.criticality OR s.base_ideal_ct_sec <> t.base_ideal_ct_sec OR s.line_id <> t.line_id",
            set={"is_current": "false", "valid_to": "current_date()"})
        .whenNotMatchedInsert(values={
            "machine_id": "s.machine_id", "line_id": "s.line_id", "plant_id": "s.plant_id",
            "machine_name": "s.machine_name", "machine_type": "s.machine_type", "criticality": "s.criticality",
            "install_year": "s.install_year", "base_ideal_ct_sec": "s.base_ideal_ct_sec",
            "valid_from": "current_date()", "valid_to": "null", "is_current": "true"})
        .execute())

# COMMAND ----------

# MAGIC %md ## Facts

# COMMAND ----------

fact_production = (S("production_shift").where(F.col("shift_date") >= cutoff)
    .select(date_key("shift_date").alias("date_key"), "shift_code", "plant_id", "line_id", "machine_id", "product_code",
            "shift_minutes", "break_minutes", "planned_maint_minutes", "planned_production_minutes",
            "unplanned_stop_minutes", "run_minutes", "ideal_cycle_time_sec", "total_count", "good_count",
            "scrap_count", "planned_qty", "changeover_flag",
            (F.col("total_count") * F.col("ideal_cycle_time_sec") / 60).alias("ideal_run_minutes"),
            (F.col("good_count") * F.col("ideal_cycle_time_sec") / 60).alias("fully_productive_minutes")))
merge_window(fact_production, "fact_production", ["date_key", "shift_code", "machine_id"])

fact_downtime = (S("downtime_event").where(F.col("shift_date") >= cutoff)
    .select("downtime_id", "event_id", "segment_no", date_key("shift_date").alias("date_key"), "shift_code",
            "plant_id", "line_id", "machine_id", "reason_code", "start_ts", "end_ts", "duration_minutes", "wo_id"))
merge_window(fact_downtime, "fact_downtime", ["downtime_id"])

fact_sensor = (S("sensor_hourly").where(F.to_date("reading_ts") >= cutoff)
    .select("reading_ts", date_key("reading_ts").alias("date_key"), "machine_id", "machine_state",
            "vibration_mm_s", "temperature_c", "pressure_bar", "motor_current_a", "dq_out_of_range"))
merge_window(fact_sensor, "fact_sensor_hourly", ["machine_id", "reading_ts"])

fact_inv = (S("inventory_snapshot").where(F.col("snapshot_date") >= cutoff)
    .select(date_key("snapshot_date").alias("date_key"), "plant_id", "material_id", "on_hand_qty", "on_order_qty",
            "received_qty", "consumed_qty", "safety_stock_qty", "reorder_point_qty", "unit_cost", "below_safety_flag"))
merge_window(fact_inv, "fact_inventory_snapshot", ["date_key", "plant_id", "material_id"])

merge_window(S("supplier_delivery").drop("_ingest_ts", "_source_file", "_source_system", "_rescued_data"),
             "fact_supplier_delivery", ["po_id"])
merge_window(S("maintenance_work_order").drop("_ingest_ts"), "fact_maintenance_work_order", ["wo_id"])

# COMMAND ----------

# Layout maintenance: liquid clustering on the columns Direct Lake / Tableau filter on most.
for t, cols in {"fact_production": "date_key, plant_id", "fact_downtime": "date_key, reason_code",
                "fact_sensor_hourly": "date_key, machine_id"}.items():
    spark.sql(f"ALTER TABLE {catalog}.gold.{t} CLUSTER BY ({cols})")
    spark.sql(f"OPTIMIZE {catalog}.gold.{t}")

# COMMAND ----------

# Gate for the orchestrator: BLOCK-level reconciliation between MES shift totals and the event log.
recon = spark.sql(f"""
  SELECT COUNT(*) AS n FROM {catalog}.gold.fact_production p
  LEFT JOIN (SELECT date_key, shift_code, machine_id, SUM(duration_minutes) AS m
             FROM {catalog}.gold.fact_downtime WHERE reason_code <> 'PL-PM'
             GROUP BY ALL) d USING (date_key, shift_code, machine_id)
  WHERE p.date_key >= CAST(date_format(date_sub(current_date(), {rebuild_days}), 'yyyyMMdd') AS INT)
    AND abs(p.unplanned_stop_minutes - coalesce(d.m, 0)) >= 0.5""").first()["n"]
status = "PASS" if recon == 0 else "FAIL"
dbutils.jobs.taskValues.set(key="dq_status", value=status)   # read by the job's condition task
dbutils.notebook.exit(status if recon == 0 else f"FAIL:mes_unplanned_reconciles_to_events={recon}")
