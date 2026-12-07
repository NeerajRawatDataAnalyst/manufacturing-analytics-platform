"""Generator determinism and physical invariants."""
import hashlib

import pandas as pd
import pytest

from generate_data import generate


def _hash(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def test_deterministic(tmp_path, small_dataset):
    generate(tmp_path, days=28, seed=42, write_sensor=False)
    for f in ["fact_production_shift.csv", "fact_downtime_event.csv", "fact_maintenance_work_order.csv",
              "fact_inventory_snapshot.csv"]:
        assert _hash(tmp_path / f) == _hash(small_dataset / f), f


def test_dimensions(small_dataset):
    m = pd.read_csv(small_dataset / "dim_machine.csv")
    assert len(m) == 40
    assert m["line_id"].nunique() == 12
    assert m["plant_id"].nunique() == 3


def test_production_invariants(small_dataset):
    p = pd.read_csv(small_dataset / "fact_production_shift.csv")
    assert (p["good_count"] <= p["total_count"]).all()
    assert (p["good_count"] + p["scrap_count"] == p["total_count"]).all()
    assert (p["run_minutes"] <= p["planned_production_minutes"] + 1e-6).all()
    balance = p["shift_minutes"] - p["break_minutes"] - p["planned_maint_minutes"] - p["unplanned_stop_minutes"] - p["run_minutes"]
    assert balance.abs().max() < 0.15
    perf = p["total_count"] * p["ideal_cycle_time_sec"] / 60 / p["run_minutes"].where(p["run_minutes"] > 0)
    assert perf.max() <= 1.0


def test_unplanned_minutes_reconcile_with_events(small_dataset):
    p = pd.read_csv(small_dataset / "fact_production_shift.csv")
    d = pd.read_csv(small_dataset / "fact_downtime_event.csv")
    d = d[d["reason_code"] != "PL-PM"]
    ev = d.groupby(["machine_id", "shift_date", "shift_code"])["duration_minutes"].sum()
    m = p.set_index(["machine_id", "shift_date", "shift_code"])["unplanned_stop_minutes"]
    diff = (m - ev.reindex(m.index).fillna(0)).abs()
    assert diff.max() < 0.5


def test_failures_have_degradation_precursor(small_dataset):
    """Average vibration in the 24h before bearing failures is clearly above the machine's running median."""
    s = pd.concat([pd.read_parquet(f) for f in (small_dataset / "sensor_hourly").glob("*/*.parquet")])
    wo = pd.read_csv(small_dataset / "fact_maintenance_work_order.csv", parse_dates=["reported_ts"])
    brg = wo[(wo["wo_type"] == "CORRECTIVE") & (wo["failure_mode"] == "BEARING")]
    if brg.empty:
        pytest.skip("no bearing failure in 28-day sample")
    run = s[s["machine_state"] == "RUNNING"]
    med = run.groupby("machine_id")["vibration_mm_s"].median()
    ratios = []
    for r in brg.itertuples():
        w = run[(run["machine_id"] == r.machine_id) & (run["reading_ts"] < r.reported_ts)
                & (run["reading_ts"] >= r.reported_ts - pd.Timedelta(hours=24))]
        if len(w):
            ratios.append(w["vibration_mm_s"].mean() / med[r.machine_id])
    assert ratios and sum(ratios) / len(ratios) > 1.5


def test_sample_data_size_budget(full_dataset):
    total = sum(f.stat().st_size for f in full_dataset.rglob("*") if f.is_file())
    assert total < 20 * 1024 * 1024
    for f in full_dataset.rglob("*"):
        if f.is_file():
            assert f.stat().st_size < 5 * 1024 * 1024, f.name
