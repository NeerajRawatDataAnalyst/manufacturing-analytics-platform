# Databricks notebook source
# MAGIC %md
# MAGIC # 04 - Feature engineering (Unity Catalog feature table)
# MAGIC PySpark port of `python/predictive_maintenance.py::build_features` / `build_labels` (the local version is the
# MAGIC unit-tested reference; both must produce the same columns).
# MAGIC
# MAGIC * Grain: machine x hour. Statistics use **only RUNNING hours** (idle / PM / down readings are nulled first).
# MAGIC * All windows are trailing (`rowsBetween(-N+1, 0)`) - no feature can see the future.
# MAGIC * Label `failure_within_48h`: a corrective work order is *reported* in `(t, t + 48h]`.
# MAGIC   Labels are written to a separate table so the scoring path can never read them.

# COMMAND ----------

dbutils.widgets.text("catalog", "mfg")
dbutils.widgets.text("horizon_h", "48")
catalog = dbutils.widgets.get("catalog")
horizon_h = int(dbutils.widgets.get("horizon_h"))
spark.sql(f"CREATE SCHEMA IF NOT EXISTS {catalog}.ml")

# COMMAND ----------

from databricks.feature_engineering import FeatureEngineeringClient
from pyspark.sql import Window
from pyspark.sql import functions as F

SENSORS = {"vibration_mm_s": "vibr", "temperature_c": "temp", "pressure_bar": "pres", "motor_current_a": "moto"}

s = spark.table(f"{catalog}.gold.fact_sensor_hourly").select("machine_id", "reading_ts", "machine_state", *SENSORS)
running = F.col("machine_state") == "RUNNING"
for c in SENSORS:
    s = s.withColumn(c, F.when(running, F.col(c)))  # null-out non-running readings

w = lambda n: Window.partitionBy("machine_id").orderBy("reading_ts").rowsBetween(-(n - 1), 0)  # noqa: E731
# hour index for slope regressions (hours since epoch)
s = s.withColumn("t_h", (F.unix_timestamp("reading_ts") / 3600).cast("double"))

feats = s
for c, short in SENSORS.items():
    feats = (feats
        .withColumn(f"{short}_mean_6h", F.avg(c).over(w(6)))
        .withColumn(f"{short}_mean_24h", F.avg(c).over(w(24)))
        .withColumn(f"{short}_std_24h", F.stddev_samp(c).over(w(24)))
        .withColumn(f"{short}_max_24h", F.max(c).over(w(24)))
        .withColumn(f"{short}_slope_24h", F.expr(f"regr_slope({c}, t_h)").over(w(24)))
        .withColumn(f"{short}_slope_72h", F.expr(f"regr_slope({c}, t_h)").over(w(72)))
        .withColumn(f"{short}_z_24v720",
                    (F.col(f"{short}_mean_24h") - F.avg(c).over(w(720))) / F.stddev_samp(c).over(w(720))))

# hours since last completed maintenance (any work order) - as-of join, backward-looking only
wo = spark.table(f"{catalog}.gold.fact_maintenance_work_order").select("machine_id", F.col("completed_ts").alias("maint_ts"))
last_maint = (feats.select("machine_id", "reading_ts")
              .join(wo, ["machine_id"]).where("maint_ts <= reading_ts")
              .groupBy("machine_id", "reading_ts").agg(F.max("maint_ts").alias("last_maint_ts")))
machine_type = spark.table(f"{catalog}.gold.dim_machine").where("is_current").select("machine_id", "machine_type")

feature_cols = [f"{sh}_{k}" for sh in SENSORS.values()
                for k in ["mean_6h", "mean_24h", "std_24h", "max_24h", "slope_24h", "slope_72h", "z_24v720"]]
features = (feats.join(last_maint, ["machine_id", "reading_ts"], "left").join(machine_type, "machine_id", "left")
            .withColumn("hours_since_maint", (F.unix_timestamp("reading_ts") - F.unix_timestamp("last_maint_ts")) / 3600)
            .select("machine_id", "reading_ts", "machine_state", "machine_type", "hours_since_maint", *feature_cols))

# COMMAND ----------

fe = FeatureEngineeringClient()
table = f"{catalog}.ml.machine_hourly_features"
if not spark.catalog.tableExists(table):
    fe.create_table(name=table, primary_keys=["machine_id", "reading_ts"], timeseries_columns="reading_ts",
                    df=features, description="Trailing sensor statistics per machine-hour (RUNNING hours only).")
else:
    fe.write_table(name=table, df=features, mode="merge")

# COMMAND ----------

# Labels: range join hour -> any corrective WO reported in (t, t + horizon]
fails = (spark.table(f"{catalog}.gold.fact_maintenance_work_order").where("wo_type = 'CORRECTIVE'")
         .select("machine_id", F.col("reported_ts").alias("fail_ts")))
hours = spark.table(table).select("machine_id", "reading_ts")
labels = (hours.join(fails, (hours.machine_id == fails.machine_id) & (fails.fail_ts > hours.reading_ts)
                     & (fails.fail_ts <= hours.reading_ts + F.expr(f"INTERVAL {horizon_h} HOURS")), "left")
          .groupBy(hours.machine_id, hours.reading_ts)
          .agg(F.max(F.when(F.col("fail_ts").isNotNull(), 1).otherwise(0)).alias("failure_within_48h")))
labels.write.format("delta").mode("overwrite").saveAsTable(f"{catalog}.ml.machine_hourly_labels")
