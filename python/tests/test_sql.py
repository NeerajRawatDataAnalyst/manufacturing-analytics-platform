"""SQL layer: DDL loads, BLOCK-level DQ checks pass, SQL OEE == Python OEE."""
import pandas as pd
import pytest

import oee
import run_sql


def test_star_schema_builds_and_block_checks_pass(small_dataset):
    con = run_sql.build(small_dataset)
    assert con.execute("SELECT COUNT(*) FROM FactProduction").fetchone()[0] > 0
    dq = run_sql.run_dq(con)
    failed = [c for c in dq if c["severity"] == "BLOCK" and c["failed_rows"] > 0]
    assert not failed, failed


def test_injected_sensor_glitches_are_caught(full_dataset):
    con = run_sql.build(full_dataset)
    dq = {c["check"]: c for c in run_sql.run_dq(con)}
    # the generator injects ~0.15% multiplicative spikes; the WARN range rule must catch some of them
    assert dq["sensor_physical_range"]["failed_rows"] > 0
    assert dq["sensor_physical_range"]["severity"] == "WARN"


def test_sql_oee_matches_python(full_dataset):
    con = run_sql.build(full_dataset)
    kpis = run_sql.run_kpis(con)
    sql = {r["plant_id"]: r["oee"] for r in kpis["oee_by_plant"]["rows"]}
    py = oee.aggregate_oee(pd.read_csv(full_dataset / "fact_production_shift.csv"), ["plant_id"])["oee"]
    for plant, v in sql.items():
        assert v == pytest.approx(py[plant], abs=1e-4)


def test_pareto_cumulative_ends_at_one(full_dataset):
    con = run_sql.build(full_dataset)
    rows = run_sql.run_kpis(con)["downtime_pareto"]["rows"]
    assert rows[-1]["cumulative_share"] == pytest.approx(1.0)
    assert all(rows[i]["minutes"] >= rows[i + 1]["minutes"] for i in range(len(rows) - 1))
