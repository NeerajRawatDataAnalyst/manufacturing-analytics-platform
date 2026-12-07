# Databricks notebook source
# MAGIC %md
# MAGIC # 02 - Silver conform (typed, deduplicated, validated)
# MAGIC * Casts Bronze to governed types, deduplicates on business keys (latest `_ingest_ts` wins).
# MAGIC * Applies the data-quality rules from `sql/05_data_quality_checks.sql` as row-level expectations:
# MAGIC   **BLOCK** rules route rows to `silver.quarantine_*`; **WARN** rules are counted and logged.
# MAGIC * Upserts into Silver with Delta `MERGE` (idempotent re-runs).

# COMMAND ----------

dbutils.widgets.text("catalog", "mfg")
dbutils.widgets.text("lookback_days", "3")
catalog = dbutils.widgets.get("catalog")
lookback_days = int(dbutils.widgets.get("lookback_days"))
spark.sql(f"CREATE SCHEMA IF NOT EXISTS {catalog}.silver")

# COMMAND ----------

from delta.tables import DeltaTable
from pyspark.sql import DataFrame, Window
from pyspark.sql import functions as F


def latest(df: DataFrame, keys: list[str]) -> DataFrame:
    w = Window.partitionBy(*keys).orderBy(F.col("_ingest_ts").desc())
    return df.withColumn("_rn", F.row_number().over(w)).where("_rn = 1").drop("_rn")


def recent(table: str) -> DataFrame:
    return spark.table(f"{catalog}.bronze.{table}").where(
        F.col("_ingest_ts") >= F.current_timestamp() - F.expr(f"INTERVAL {lookback_days} DAYS"))


def split_by_rules(df: DataFrame, block_rules: dict[str, str]) -> tuple[DataFrame, DataFrame]:
    """Returns (valid, quarantined). Quarantined rows carry the list of failed rule names."""
    failed = F.array_compact(F.array(*[F.when(~F.expr(expr), F.lit(name)) for name, expr in block_rules.items()]))
    tagged = df.withColumn("_dq_failed", failed)
    return tagged.where(F.size("_dq_failed") == 0).drop("_dq_failed"), tagged.where(F.size("_dq_failed") > 0)


def upsert(df: DataFrame, table: str, keys: list[str]) -> None:
    target = f"{catalog}.silver.{table}"
    if not spark.catalog.tableExists(target):
        df.write.format("delta").option("delta.enableChangeDataFeed", "true").saveAsTable(target)
        return
    cond = " AND ".join(f"t.{k} <=> s.{k}" for k in keys)
    (DeltaTable.forName(spark, target).alias("t")
        .merge(df.alias("s"), cond)
        .whenMatchedUpdateAll()
        .whenNotMatchedInsertAll()
        .execute())


def quarantine(df: DataFrame, table: str) -> int:
    n = df.count()
    if n:
        df.withColumn("_quarantined_ts", F.current_timestamp()) \
          .write.format("delta").mode("append").option("mergeSchema", "true") \
          .saveAsTable(f"{catalog}.silver.quarantine_{table}")
    return n

# COMMAND ----------

# MAGIC %md ## Production (machine x shift)

# COMMAND ----------

prod = latest(recent("mes_production_shift"), ["shift_date", "shift_code", "machine_id"]).select(
    F.to_date("shift_date").alias("shift_date"), "shift_code", "plant_id", "line_id", "machine_id", "product_code",
    *[F.col(c).cast("double").alias(c) for c in [
        "shift_minutes", "break_minutes", "planned_maint_minutes", "planned_production_minutes",
        "unplanned_stop_minutes", "run_minutes", "ideal_cycle_time_sec"]],
    *[F.col(c).cast("bigint").alias(c) for c in ["total_count", "good_count", "scrap_count", "planned_qty"]],
    F.col("changeover_flag").cast("int").alias("changeover_flag"),
    "_source_file", "_ingest_ts",
)
PROD_RULES = {
    "good_le_total": "good_count <= total_count",
    "scrap_plus_good_eq_total": "good_count + scrap_count = total_count",
    "run_le_planned_production": "run_minutes <= planned_production_minutes + 0.01",
    "ideal_ct_positive": "ideal_cycle_time_sec > 0",
    "time_balance_shift": "abs(shift_minutes - break_minutes - planned_maint_minutes - unplanned_stop_minutes - run_minutes) < 0.5",
}
ok, bad = split_by_rules(prod, PROD_RULES)
upsert(ok, "production_shift", ["shift_date", "shift_code", "machine_id"])
print("production quarantined:", quarantine(bad, "production_shift"))

# WARN: performance > 100% means wrong ideal CT master data or double counting - log, never cap.
perf_warn = ok.where("total_count * ideal_cycle_time_sec / 60 > run_minutes * 1.02").count()
print("WARN performance_le_100pct violations:", perf_warn)

# COMMAND ----------

# MAGIC %md ## Downtime events (segments split at shift boundaries)

# COMMAND ----------

reasons = spark.table(f"{catalog}.bronze.mes_reason_code").select("reason_code").distinct()
dt = latest(recent("mes_downtime_event"), ["downtime_id"]).select(
    "downtime_id", "event_id", F.col("segment_no").cast("int").alias("segment_no"), "machine_id", "line_id", "plant_id",
    F.to_date("shift_date").alias("shift_date"), "shift_code", "reason_code",
    F.to_timestamp("start_ts").alias("start_ts"), F.to_timestamp("end_ts").alias("end_ts"),
    F.col("duration_minutes").cast("double").alias("duration_minutes"), "wo_id", "_source_file", "_ingest_ts",
).join(reasons.withColumn("_known", F.lit(True)), "reason_code", "left")
ok, bad = split_by_rules(dt, {
    "downtime_reason_code_known": "_known IS NOT NULL",
    "downtime_end_after_start": "end_ts > start_ts",
})
upsert(ok.drop("_known"), "downtime_event", ["downtime_id"])
print("downtime quarantined:", quarantine(bad.drop("_known"), "downtime_event"))

# COMMAND ----------

# MAGIC %md ## Sensor hourly (SCADA historian export) - WARN-only rules, never drop telemetry

# COMMAND ----------

sensor = latest(recent("scada_sensor_hourly"), ["machine_id", "reading_ts"]).select(
    F.to_timestamp("reading_ts").alias("reading_ts"), "machine_id", "machine_state",
    *[F.col(c).cast("float").alias(c) for c in ["vibration_mm_s", "temperature_c", "pressure_bar", "motor_current_a"]],
    "_ingest_ts",
)
# Physical-range rule flags (not drops) glitches; feature engineering uses robust statistics downstream.
sensor = sensor.withColumn(
    "dq_out_of_range",
    (F.col("vibration_mm_s") > 50) | (F.col("temperature_c") > 150) | (F.col("motor_current_a") < 0))
upsert(sensor, "sensor_hourly", ["machine_id", "reading_ts"])

# COMMAND ----------

# MAGIC %md ## CMMS work orders, ERP inventory and deliveries, master data

# COMMAND ----------

wo = latest(recent("cmms_maintenance_work_order"), ["wo_id"]).select(
    "wo_id", "machine_id", "plant_id", "wo_type", "priority", "failure_mode", "reason_code",
    *[F.to_timestamp(c).alias(c) for c in ["reported_ts", "work_start_ts", "completed_ts"]],
    F.col("downtime_minutes").cast("double").alias("downtime_minutes"),
    F.col("labor_hours").cast("double").alias("labor_hours"), F.col("parts_cost").cast("decimal(12,2)").alias("parts_cost"),
    "finding", "status", "_ingest_ts")
ok, bad = split_by_rules(wo, {"wo_completed_after_reported": "completed_ts >= reported_ts"})
upsert(ok, "maintenance_work_order", ["wo_id"])
quarantine(bad, "maintenance_work_order")

inv = latest(recent("erp_inventory_snapshot"), ["snapshot_date", "plant_id", "material_id"]).withColumn(
    "snapshot_date", F.to_date("snapshot_date"))
ok, bad = split_by_rules(inv, {"inventory_non_negative": "on_hand_qty >= 0"})
upsert(ok, "inventory_snapshot", ["snapshot_date", "plant_id", "material_id"])
quarantine(bad, "inventory_snapshot")

po = latest(recent("erp_supplier_delivery"), ["po_id"])
ok, bad = split_by_rules(po, {"delivery_dates_consistent": "delivered_date IS NULL OR delivered_date >= order_date"})
upsert(ok, "supplier_delivery", ["po_id"])
quarantine(bad, "supplier_delivery")

for entity, keys in {"plant": ["plant_id"], "line": ["line_id"], "machine": ["machine_id"], "product": ["product_code"],
                     "shift": ["shift_code"], "material": ["material_id"], "supplier": ["supplier_id"]}.items():
    system = "erp" if entity in ("material", "supplier") else "mdm"
    upsert(latest(spark.table(f"{catalog}.bronze.{system}_{entity}"), keys).drop("_rescued_data"), f"dim_{entity}", keys)
upsert(latest(spark.table(f"{catalog}.bronze.mes_reason_code"), ["reason_code"]).drop("_rescued_data"),
       "dim_reason_code", ["reason_code"])
