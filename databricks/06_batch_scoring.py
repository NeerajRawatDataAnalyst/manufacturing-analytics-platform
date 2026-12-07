# Databricks notebook source
# MAGIC %md
# MAGIC # 06 - Batch scoring -> `gold.fact_machine_risk_score`
# MAGIC Scores the latest RUNNING hours with the **@champion** model, applies the threshold stored on the model
# MAGIC version (chosen on validation, never on test), and appends results with full lineage
# MAGIC (`model_version`, `scored_at`). Power BI "AI Insights" reads this table in Direct Lake mode.
# MAGIC Also writes a daily feature-drift snapshot (PSI vs. training window) for `docs/monitoring.md` alerts.

# COMMAND ----------

dbutils.widgets.text("catalog", "mfg")
dbutils.widgets.text("score_hours", "24")
catalog = dbutils.widgets.get("catalog")
score_hours = int(dbutils.widgets.get("score_hours"))
MODEL_NAME = f"{catalog}.ml.pdm_failure_48h"

# COMMAND ----------

import mlflow
import numpy as np
from databricks.feature_engineering import FeatureEngineeringClient
from mlflow import MlflowClient
from pyspark.sql import functions as F

mlflow.set_registry_uri("databricks-uc")
client = MlflowClient()
champ = client.get_model_version_by_alias(MODEL_NAME, "champion")
threshold = float(champ.tags.get("decision_threshold", "0.5"))

batch = (spark.table(f"{catalog}.ml.machine_hourly_features")
         .where(F.col("reading_ts") >= F.expr(f"current_timestamp() - INTERVAL {score_hours} HOURS"))
         .where("machine_state = 'RUNNING'").select("machine_id", "reading_ts"))

fe = FeatureEngineeringClient()
scored = fe.score_batch(model_uri=f"models:/{MODEL_NAME}@champion", df=batch, result_type="array<double>")
risk = (scored.select("machine_id", "reading_ts", F.col("prediction")[1].alias("risk_score"))
        .withColumn("date_key", F.date_format("reading_ts", "yyyyMMdd").cast("int"))
        .withColumn("alert_flag", F.col("risk_score") >= F.lit(threshold))
        .withColumn("decision_threshold", F.lit(threshold))
        .withColumn("model_name", F.lit(MODEL_NAME))
        .withColumn("model_version", F.lit(int(champ.version)))
        .withColumn("scored_at", F.current_timestamp()))
risk.write.format("delta").mode("append").saveAsTable(f"{catalog}.gold.fact_machine_risk_score")
print("alerts:", risk.where("alert_flag").select("machine_id").distinct().count())

# COMMAND ----------

# Feature drift: population stability index per feature, last 7 days vs. training window (Jan-Jul).
feats = spark.table(f"{catalog}.ml.machine_hourly_features").where("machine_state = 'RUNNING'")
ref = feats.where("reading_ts < '2025-08-01'")
cur = feats.where(F.col("reading_ts") >= F.expr("current_timestamp() - INTERVAL 7 DAYS"))
cols = [c for c in feats.columns if c.endswith(("_mean_24h", "_std_24h", "_z_24v720"))]


def psi(col: str, bins: int = 10) -> float:
    edges = ref.approxQuantile(col, [i / bins for i in range(1, bins)], 0.01)
    edges = [-float("inf")] + sorted(set(edges)) + [float("inf")]
    def dist(df):  # one column, hourly grain -> small enough to bin on the driver
        v = df.select(col).dropna().toPandas()[col].to_numpy()
        counts, _ = np.histogram(v, bins=np.array(edges))
        return counts / max(counts.sum(), 1) + 1e-6
    p, q = dist(ref), dist(cur)
    return float(np.sum((q - p) * np.log(q / p)))


drift = spark.createDataFrame([(c, psi(c)) for c in cols], "feature string, psi double") \
    .withColumn("model_version", F.lit(int(champ.version))).withColumn("measured_at", F.current_timestamp())
drift.write.format("delta").mode("append").saveAsTable(f"{catalog}.ml.feature_drift_psi")
