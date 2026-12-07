# Fabric notebook source
# Lakehouse table maintenance for Direct Lake (called by fabric/pipelines/pl_gold_refresh.json).
# Gold Delta tables written by Databricks are reached through a OneLake shortcut; tables that Power BI
# reads heavily are copied into Fabric-owned Delta so they can be V-Ordered (Direct Lake transcodes
# V-Ordered parquet faster and with less memory).

# PARAMETERS CELL ********************
tables = "fact_production,fact_downtime,fact_sensor_hourly,fact_machine_risk_score"
source_lakehouse = "lh_gold_shortcuts"   # shortcuts to Databricks Unity Catalog gold storage
target_lakehouse = "lh_gold"             # Fabric-owned, V-Ordered copies used by Direct Lake

# CELL ********************
from delta.tables import DeltaTable

spark.conf.set("spark.sql.parquet.vorder.default", "true")   # V-Order on write (Fabric Spark)

for t in [x.strip() for x in tables.split(",") if x.strip()]:
    src = spark.read.table(f"{source_lakehouse}.{t}")
    target = f"{target_lakehouse}.{t}"
    # Full copy is fine at this scale (< 1M rows/table/year); switch to CDF-based incremental merge beyond that.
    src.write.format("delta").mode("overwrite").option("overwriteSchema", "true").saveAsTable(target)
    spark.sql(f"OPTIMIZE {target} VORDER")
    spark.sql(f"VACUUM {target} RETAIN 168 HOURS")
    print(f"maintained {target}: {spark.read.table(target).count()} rows")
