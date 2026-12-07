"""Leakage-safety and correctness tests for the predictive maintenance pipeline."""
import numpy as np
import pandas as pd
import pytest

import predictive_maintenance as pm


def test_rolling_slope_matches_polyfit():
    rng = np.random.default_rng(0)
    y = 0.3 * np.arange(200) + rng.normal(0, 1, 200)
    s = pm.rolling_slope(y, 24)
    expected = np.polyfit(np.arange(24), y[100:124], 1)[0]
    assert s[123] == pytest.approx(expected, rel=1e-6)


def test_rolling_slope_handles_nan():
    y = np.arange(50, dtype=float) * 2.0
    y[[10, 20, 30]] = np.nan
    assert pm.rolling_slope(y, 24)[40] == pytest.approx(2.0)


def _toy():
    ts = pd.date_range("2025-01-01", periods=200, freq="h")
    sensors = pd.DataFrame({"reading_ts": ts, "machine_id": "M01", "machine_state": "RUNNING",
                            "vibration_mm_s": np.linspace(1, 3, 200), "temperature_c": 50.0,
                            "pressure_bar": 6.0, "motor_current_a": 20.0})
    wo = pd.DataFrame({"wo_id": ["W1"], "machine_id": ["M01"], "wo_type": ["CORRECTIVE"],
                       "reported_ts": ["2025-01-05 10:30:00"], "completed_ts": ["2025-01-05 14:00:00"]})
    machines = pd.DataFrame({"machine_id": ["M01"], "machine_type": ["CNC_MILL"]})
    return sensors, wo, machines


def test_features_do_not_use_future():
    sensors, wo, machines = _toy()
    f1 = pm.build_features(sensors, wo, machines)
    s2 = sensors.copy()
    s2.loc[150:, "vibration_mm_s"] = 99.0  # perturb the future
    f2 = pm.build_features(s2, wo, machines)
    cols = [c for c in f1.columns if c.startswith("vibr")]
    pd.testing.assert_frame_equal(f1.loc[:149, cols], f2.loc[:149, cols])


def test_labels_horizon():
    sensors, wo, machines = _toy()
    f = pm.build_features(sensors, wo, machines)
    y = pm.build_labels(f, wo, horizon_h=48)
    fail = pd.Timestamp("2025-01-05 10:30:00")
    positive_ts = f.loc[y == 1, "reading_ts"]
    assert positive_ts.min() == pd.Timestamp("2025-01-03 11:00:00")   # first hour with fail - t <= 48h
    assert positive_ts.max() == pd.Timestamp("2025-01-05 10:00:00")   # last hour strictly before failure
    assert len(positive_ts) == 48


def test_time_split_embargo():
    ts = pd.date_range("2025-07-25", "2025-10-05", freq="h")
    f = pd.DataFrame({"reading_ts": ts})
    tr, va, te = pm.time_split(f, horizon_h=48)
    assert f.loc[tr, "reading_ts"].max() < pd.Timestamp("2025-07-30")
    assert f.loc[va, "reading_ts"].min() >= pd.Timestamp("2025-08-01")
    assert f.loc[va, "reading_ts"].max() < pd.Timestamp("2025-09-29")
    assert f.loc[te, "reading_ts"].min() >= pd.Timestamp("2025-10-01")
    assert not (tr & va).any() and not (va & te).any()


def test_model_smoke_on_small_dataset(small_dataset):
    sensors = pm.load_sensors(small_dataset)
    wo = pd.read_csv(small_dataset / "fact_maintenance_work_order.csv")
    machines = pd.read_csv(small_dataset / "dim_machine.csv")
    f = pm.build_features(sensors, wo, machines)
    f["label"] = pm.build_labels(f, wo)
    f = f[f["machine_state"] == "RUNNING"]
    if f["label"].sum() < 5:
        pytest.skip("too few positives in 28-day sample")
    cols = pm.feature_columns(f)
    model = pm.train_model(f[cols], f["label"])
    p = model.predict_proba(f[cols])[:, 1]
    assert p.shape[0] == len(f) and np.isfinite(p).all()


def test_forecast_metrics():
    assert pm.mape([100, 0, 200], [110, 5, 180]) == pytest.approx((0.1 + 0.1) / 2)
    assert pm.wape([100, 100], [90, 120]) == pytest.approx(30 / 200)
