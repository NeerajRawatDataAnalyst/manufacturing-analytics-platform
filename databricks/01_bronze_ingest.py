# Databricks notebook source
# MAGIC %md
# MAGIC # 01 - Bronze ingest (Auto Loader -> Delta)
# MAGIC Lands raw MES / CMMS / ERP extracts (written by ADF via the self-hosted IR into the landing zone) and
# MAGIC SCADA hourly telemetry exports into append-only Bronze Delta tables. No business logic here: schema is
# MAGIC inferred + evolved, every row carries lineage columns (`_source_file`, `_ingest_ts`, `_batch_id`).
# MAGIC
# MAGIC Landing layout (one folder per source entity, partitioned by load date):
# MAGIC `abfss://landing@<storage>.dfs.core.windows.net/<system>/<entity>/load_date=YYYY-MM-DD/*.parquet`

# COMMAND ----------

dbutils.widgets.text("catalog", "mfg")
dbutils.widgets.text("landing_root", "abfss://landing@stmfglanding.dfs.core.windows.net")
dbutils.widgets.text("checkpoint_root", "abfss://checkpoints@stmfglanding.dfs.core.windows.net/bronze")

catalog = dbutils.widgets.get("catalog")
landing_root = dbutils.widgets.get("landing_root").rstrip("/")
checkpoint_root = dbutils.widgets.get("checkpoint_root").rstrip("/")

spark.sql(f"CREATE SCHEMA IF NOT EXISTS {catalog}.bronze")

# COMMAND ----------

from pyspark.sql import functions as F

# source system -> entities. Format is parquet for ADF copies; SCADA historian export is CSV.
SOURCES = {
    "mes":   {"format": "parquet", "entities": ["production_shift", "downtime_event", "reason_code"]},
    "cmms":  {"format": "parquet", "entities": ["maintenance_work_order"]},
    "erp":   {"format": "parquet", "entities": ["inventory_snapshot", "supplier_delivery", "material", "supplier"]},
    "scada": {"format": "csv",     "entities": ["sensor_hourly"]},
    "mdm":   {"format": "parquet", "entities": ["plant", "line", "machine", "product", "shift"]},
}


def ingest(system: str, entity: str, fmt: str) -> None:
    target = f"{catalog}.bronze.{system}_{entity}"
    reader = (
        spark.readStream.format("cloudFiles")
        .option("cloudFiles.format", fmt)
        .option("cloudFiles.schemaLocation", f"{checkpoint_root}/_schemas/{system}_{entity}")
        .option("cloudFiles.schemaEvolutionMode", "addNewColumns")
        .option("cloudFiles.inferColumnTypes", "true")
        .option("rescuedDataColumn", "_rescued_data")
    )
    if fmt == "csv":
        reader = reader.option("header", "true")
    df = (
        reader.load(f"{landing_root}/{system}/{entity}/")
        .withColumn("_source_file", F.col("_metadata.file_path"))
        .withColumn("_ingest_ts", F.current_timestamp())
        .withColumn("_source_system", F.lit(system))
    )
    (
        df.writeStream.format("delta")
        .option("checkpointLocation", f"{checkpoint_root}/{system}_{entity}")
        .option("mergeSchema", "true")
        .trigger(availableNow=True)          # incremental batch: process new files, then stop
        .toTable(target)
        .awaitTermination()
    )
    print(f"ingested -> {target}")


# COMMAND ----------

for system, cfg in SOURCES.items():
    for entity in cfg["entities"]:
        ingest(system, entity, cfg["format"])

# COMMAND ----------

# Rescued-data monitor: any row with unparseable columns is a schema-drift signal for the source owner.
drift = []
for system, cfg in SOURCES.items():
    for entity in cfg["entities"]:
        t = f"{catalog}.bronze.{system}_{entity}"
        n = spark.table(t).where("_rescued_data IS NOT NULL AND _ingest_ts >= current_timestamp() - INTERVAL 1 DAY").count()
        if n:
            drift.append((t, n))
if drift:
    print("WARN schema drift (rescued rows in last 24h):", drift)
