"""
Local runner for the SQL layer: builds the gold star schema in DuckDB from sample-data/,
creates the gold KPI views, runs the KPI queries and the data-quality checks.

Usage:
    python python/run_sql.py                 # print KPI results + DQ summary, write outputs/sql_results.json
    python python/run_sql.py --db gold.duckdb  # persist the database file
"""
from __future__ import annotations

import argparse
import json
import re
import time
from pathlib import Path

import duckdb

REPO_ROOT = Path(__file__).resolve().parents[1]
SQL_DIR = REPO_ROOT / "sql"
DATA_DIR = REPO_ROOT / "sample-data"
OUT_DIR = REPO_ROOT / "python" / "outputs"


def _statements(sql: str) -> list[str]:
    sql = re.sub(r"--[^\n]*", "", sql)  # strip line comments (they may contain ";")
    return [s.strip() for s in sql.split(";") if s.strip()]


def _tagged(sql: str, tag: str) -> list[tuple[str, str, str]]:
    """Split a file into (name, severity, statement) using '-- name:' / '-- check:' tags."""
    out = []
    for block in re.split(rf"(?m)^-- {tag}:", sql)[1:]:
        header, _, body = block.partition("\n")
        parts = [p.strip() for p in header.split("|")]
        stmt = body.strip().rstrip(";").strip()
        severity = parts[1].split()[0] if len(parts) > 1 and parts[1] else ""
        out.append((parts[0], severity, stmt))
    return out


def build(data_dir: Path = DATA_DIR, db_path: str = ":memory:") -> duckdb.DuckDBPyConnection:
    con = duckdb.connect(db_path)
    data = data_dir.resolve().as_posix()
    for f in ["01_star_schema_ddl.sql", "02_load_local.sql", "03_gold_views.sql"]:
        sql = (SQL_DIR / f).read_text().replace("{{DATA_DIR}}", data)
        for stmt in _statements(sql):
            con.execute(stmt)
    return con


def run_kpis(con) -> dict:
    res = {}
    for name, _, stmt in _tagged((SQL_DIR / "04_kpi_queries.sql").read_text(), "name"):
        t0 = time.perf_counter()
        df = con.execute(stmt).fetchdf()
        res[name] = {"ms": round((time.perf_counter() - t0) * 1000, 1), "rows": json.loads(df.to_json(orient="records"))}
    return res


def run_dq(con) -> list[dict]:
    out = []
    for name, sev, stmt in _tagged((SQL_DIR / "05_data_quality_checks.sql").read_text(), "check"):
        failed = int(con.execute(stmt).fetchone()[0])
        out.append({"check": name, "severity": sev, "failed_rows": failed, "status": "PASS" if failed == 0 else "FAIL"})
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=":memory:")
    args = ap.parse_args()
    t0 = time.perf_counter()
    con = build(DATA_DIR, args.db)
    load_s = time.perf_counter() - t0
    counts = {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in
              ["FactProduction", "FactDowntime", "FactSensorHourly", "FactInventorySnapshot",
               "FactSupplierDelivery", "FactMaintenanceWorkOrder", "DimDate", "DimMachine"]}
    kpis = run_kpis(con)
    dq = run_dq(con)
    result = {"load_seconds": round(load_s, 2), "row_counts": counts, "kpis": kpis, "dq": dq}
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "sql_results.json").write_text(json.dumps(result, indent=2, default=str))
    print(f"Loaded star schema in {load_s:.2f}s: {counts}")
    for name, r in kpis.items():
        print(f"\n== {name} ({r['ms']} ms)")
        for row in r["rows"][:15]:
            print("  ", row)
    print("\n== Data quality")
    for c in dq:
        print(f"  [{c['status']}] {c['severity']:5} {c['check']}: {c['failed_rows']}")


if __name__ == "__main__":
    main()
