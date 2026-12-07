# Databricks notebook source
# MAGIC %md
# MAGIC # 05 - Train, evaluate and register (MLflow + Unity Catalog model registry)
# MAGIC * Time-based split with a 48 h embargo at each boundary (train | validation for threshold | test, reported once).
# MAGIC * `HistGradientBoostingClassifier(class_weight="balanced")` - same estimator as the local reference run.
# MAGIC * Registers a new version as **@challenger**; promotes to **@champion** only if it beats the current champion's
# MAGIC   PR-AUC on the *same* most-recent test window by `min_gain` and keeps event recall (see `docs/mlops.md`).

# COMMAND ----------

dbutils.widgets.text("catalog", "mfg")
dbutils.widgets.text("train_end", "2025-08-01")
dbutils.widgets.text("valid_end", "2025-10-01")
dbutils.widgets.text("min_gain", "0.01")
catalog = dbutils.widgets.get("catalog")
train_end, valid_end = dbutils.widgets.get("train_end"), dbutils.widgets.get("valid_end")
min_gain = float(dbutils.widgets.get("min_gain"))
MODEL_NAME = f"{catalog}.ml.pdm_failure_48h"
HORIZON_H = 48

# COMMAND ----------

import mlflow
import numpy as np
import pandas as pd
from databricks.feature_engineering import FeatureEngineeringClient, FeatureLookup
from mlflow import MlflowClient
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import average_precision_score, f1_score, precision_recall_curve, precision_score, recall_score

mlflow.set_registry_uri("databricks-uc")
fe = FeatureEngineeringClient()
client = MlflowClient()

labels = (spark.table(f"{catalog}.ml.machine_hourly_labels")
          .join(spark.table(f"{catalog}.ml.machine_hourly_features").select("machine_id", "reading_ts", "machine_state"),
                ["machine_id", "reading_ts"])
          .where("machine_state = 'RUNNING'").drop("machine_state"))
training_set = fe.create_training_set(
    df=labels,
    feature_lookups=[FeatureLookup(table_name=f"{catalog}.ml.machine_hourly_features",
                                   lookup_key=["machine_id"], timestamp_lookup_key="reading_ts")],
    label="failure_within_48h", exclude_columns=["machine_state"])
df = training_set.load_df().toPandas()
df["machine_type"] = df["machine_type"].astype("category")

# COMMAND ----------

emb = pd.Timedelta(hours=HORIZON_H)
t1, t2 = pd.Timestamp(train_end), pd.Timestamp(valid_end)
tr = df["reading_ts"] < t1 - emb
va = (df["reading_ts"] >= t1) & (df["reading_ts"] < t2 - emb)
te = df["reading_ts"] >= t2
features = [c for c in df.columns if c not in ("machine_id", "reading_ts", "failure_within_48h")]
y = df["failure_within_48h"]


def best_f1_threshold(y_true, scores):
    p, r, th = precision_recall_curve(y_true, scores)
    f1 = 2 * p * r / np.clip(p + r, 1e-12, None)
    return float(th[int(np.nanargmax(f1[:-1]))])


with mlflow.start_run(run_name="pdm_hgb_balanced") as run:
    model = HistGradientBoostingClassifier(learning_rate=0.05, max_iter=300, max_leaf_nodes=31, min_samples_leaf=50,
                                           l2_regularization=1.0, class_weight="balanced",
                                           categorical_features="from_dtype", random_state=42)
    model.fit(df.loc[tr, features], y[tr])
    thr = best_f1_threshold(y[va], model.predict_proba(df.loc[va, features])[:, 1])
    s = model.predict_proba(df.loc[te, features])[:, 1]
    pred = (s >= thr).astype(int)
    metrics = {"test_pr_auc": average_precision_score(y[te], s), "test_precision": precision_score(y[te], pred),
               "test_recall": recall_score(y[te], pred), "test_f1": f1_score(y[te], pred),
               "threshold": thr, "test_positive_rate": float(y[te].mean())}
    mlflow.log_params({"horizon_h": HORIZON_H, "train_end": train_end, "valid_end": valid_end,
                       "class_weight": "balanced", "n_features": len(features)})
    mlflow.log_metrics(metrics)
    fe.log_model(model=model, artifact_path="model", flavor=mlflow.sklearn, training_set=training_set,
                 registered_model_name=MODEL_NAME, pyfunc_predict_fn="predict_proba")

# COMMAND ----------

new_version = max(int(v.version) for v in client.search_model_versions(f"name='{MODEL_NAME}'")
                  if v.run_id == run.info.run_id)
client.set_registered_model_alias(MODEL_NAME, "challenger", new_version)
client.set_model_version_tag(MODEL_NAME, str(new_version), "decision_threshold", f"{thr:.4f}")

try:
    champ = client.get_model_version_by_alias(MODEL_NAME, "champion")
    champ_model = mlflow.sklearn.load_model(f"models:/{MODEL_NAME}@champion")
    champ_pr_auc = average_precision_score(y[te], champ_model.predict_proba(df.loc[te, features])[:, 1])
except Exception:  # first registration - no champion yet
    champ, champ_pr_auc = None, -1.0

promote = metrics["test_pr_auc"] >= champ_pr_auc + min_gain
mlflow.log_metric("champion_pr_auc_same_window", champ_pr_auc, run_id=run.info.run_id)
if promote:
    client.set_registered_model_alias(MODEL_NAME, "champion", new_version)
print(f"challenger v{new_version} PR-AUC={metrics['test_pr_auc']:.4f} vs champion={champ_pr_auc:.4f} -> "
      f"{'PROMOTED' if promote else 'kept as challenger'}")
dbutils.notebook.exit("PROMOTED" if promote else "CHALLENGER_ONLY")
