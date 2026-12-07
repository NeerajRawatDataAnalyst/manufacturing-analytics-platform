"""
Predictive maintenance + production forecast on the synthetic plant data.

Predictive maintenance
----------------------
* Grain: machine x hour, scored only while the machine is RUNNING.
* Label: an equipment failure (CMMS corrective work order) starts within the next HORIZON_H hours.
* Features (strictly backward-looking, computed per machine):
    rolling mean 6h/24h, std 24h, max 24h, OLS slope 24h/72h, 24h-vs-720h baseline z-score
    for vibration, temperature, pressure and motor current; hours since last maintenance; machine type.
* Time-based split with an embargo of HORIZON_H hours at each boundary (no label leakage):
    train Jan-Jul | validation Aug-Sep (threshold selection) | test Oct-Dec (reported once).
* Model: HistGradientBoostingClassifier(class_weight="balanced"); baseline: vibration z-score rule.
* Metrics: PR-AUC, precision/recall/F1 at the validation-chosen threshold, event-level recall
  (failures with >= 1 alert in the HORIZON_H hours before), median alert lead time, false alerts.

Forecast
--------
Daily good units (all plants). Train Jan-Sep, test Oct-Dec. Models: seasonal-naive (t-7),
Holt-Winters (statsmodels, additive weekly seasonality) and a linear regression on the *planned*
production minutes from the MPS (known in advance) + day-of-week. Reports MAPE (days with output) and WAPE.

Usage:
    python python/predictive_maintenance.py
"""
from __future__ import annotations

import json
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LinearRegression
from sklearn.metrics import average_precision_score, precision_recall_curve, precision_score, recall_score, f1_score

REPO_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = REPO_ROOT / "sample-data"
OUT_DIR = REPO_ROOT / "python" / "outputs"
SENSORS = ["vibration_mm_s", "temperature_c", "pressure_bar", "motor_current_a"]
HORIZON_H = 48
SPLITS = {"train_end": "2025-08-01", "valid_end": "2025-10-01"}
SEED = 42


# ------------------------------------------------------------------ loading
def load_sensors(data_dir: Path = DATA_DIR) -> pd.DataFrame:
    files = sorted((data_dir / "sensor_hourly").glob("plant=*/part-0.parquet"))
    df = pd.concat([pd.read_parquet(f) for f in files], ignore_index=True)
    df["reading_ts"] = pd.to_datetime(df["reading_ts"])
    return df.sort_values(["machine_id", "reading_ts"]).reset_index(drop=True)


# ------------------------------------------------------------------ features
def rolling_slope(y: np.ndarray, window: int, min_frac: float = 0.25) -> np.ndarray:
    """Trailing OLS slope (units per hour) over `window` rows, NaN-aware, vectorised via rolling sums."""
    y = np.asarray(y, dtype=float)
    t = np.arange(len(y), dtype=float) - len(y) / 2.0  # centre to limit cancellation
    m = ~np.isnan(y)
    y0, t0 = np.where(m, y, 0.0), np.where(m, t, 0.0)

    def s(a):
        return pd.Series(a).rolling(window, min_periods=1).sum().to_numpy()

    n, sx, sy, sxy, sxx = s(m.astype(float)), s(t0), s(y0), s(t0 * y0), s(t0 * t0)
    den = n * sxx - sx * sx
    with np.errstate(invalid="ignore", divide="ignore"):
        slope = (n * sxy - sx * sy) / den
    slope[(n < max(3, window * min_frac)) | (den <= 0)] = np.nan
    return slope


def build_features(sensors: pd.DataFrame, work_orders: pd.DataFrame, machines: pd.DataFrame) -> pd.DataFrame:
    """One row per machine-hour. Only values observed while RUNNING feed the statistics."""
    out = []
    maint_end = work_orders.assign(completed_ts=pd.to_datetime(work_orders["completed_ts"]))
    for mid, g in sensors.groupby("machine_id", sort=True):
        g = g.sort_values("reading_ts").reset_index(drop=True)
        running = (g["machine_state"] == "RUNNING").to_numpy()
        f = pd.DataFrame({"machine_id": mid, "reading_ts": g["reading_ts"], "machine_state": g["machine_state"]})
        for s in SENSORS:
            v = g[s].to_numpy(dtype=float).copy()
            v[~running] = np.nan
            sv = pd.Series(v)
            short = s.split("_")[0][:4]
            f[f"{short}_mean_6h"] = sv.rolling(6, min_periods=2).mean().to_numpy()
            m24 = sv.rolling(24, min_periods=6).mean()
            f[f"{short}_mean_24h"] = m24.to_numpy()
            f[f"{short}_std_24h"] = sv.rolling(24, min_periods=6).std().to_numpy()
            f[f"{short}_max_24h"] = sv.rolling(24, min_periods=6).max().to_numpy()
            f[f"{short}_slope_24h"] = rolling_slope(v, 24)
            f[f"{short}_slope_72h"] = rolling_slope(v, 72)
            base_m = sv.rolling(720, min_periods=48).mean()
            base_s = sv.rolling(720, min_periods=48).std()
            f[f"{short}_z_24v720"] = ((m24 - base_m) / base_s).to_numpy()
        # hours since last completed maintenance (any WO) - known at time t
        ends = np.sort(maint_end.loc[maint_end["machine_id"] == mid, "completed_ts"].to_numpy().astype("datetime64[ns]"))
        ts = f["reading_ts"].to_numpy().astype("datetime64[ns]")
        idx = np.searchsorted(ends, ts, side="right") - 1
        last = np.full(len(ts), np.datetime64("NaT", "ns"))
        last[idx >= 0] = ends[idx[idx >= 0]]
        f["hours_since_maint"] = (ts - last) / np.timedelta64(1, "h")
        out.append(f)
    feats = pd.concat(out, ignore_index=True)
    mt = machines.set_index("machine_id")["machine_type"]
    feats["machine_type_code"] = feats["machine_id"].map(mt).astype("category").cat.codes
    return feats


def build_labels(feats: pd.DataFrame, work_orders: pd.DataFrame, horizon_h: int = HORIZON_H) -> pd.Series:
    """1 if a corrective work order (failure) is reported in (t, t + horizon]."""
    corr = work_orders[work_orders["wo_type"] == "CORRECTIVE"].copy()
    corr["reported_ts"] = pd.to_datetime(corr["reported_ts"])
    y = np.zeros(len(feats), dtype=np.int8)
    for mid, idx in feats.groupby("machine_id").indices.items():
        fail = np.sort(corr.loc[corr["machine_id"] == mid, "reported_ts"].to_numpy())
        if len(fail) == 0:
            continue
        ts = feats["reading_ts"].to_numpy()[idx]
        nxt = np.searchsorted(fail, ts, side="right")  # first failure strictly after t
        has = nxt < len(fail)
        delta = np.full(len(ts), np.inf)
        delta[has] = (fail[nxt[has]] - ts[has]) / np.timedelta64(1, "h")
        y[idx] = (delta <= horizon_h).astype(np.int8)
    return pd.Series(y, index=feats.index, name="label")


def time_split(feats: pd.DataFrame, horizon_h: int = HORIZON_H, splits: dict = SPLITS):
    """Masks for train/valid/test with an embargo: rows whose label window crosses a boundary are dropped."""
    ts = feats["reading_ts"]
    t1, t2 = pd.Timestamp(splits["train_end"]), pd.Timestamp(splits["valid_end"])
    emb = pd.Timedelta(hours=horizon_h)
    train = ts < (t1 - emb)
    valid = (ts >= t1) & (ts < (t2 - emb))
    test = ts >= t2
    return train, valid, test


FEATURE_EXCLUDE = {"machine_id", "reading_ts", "machine_state", "label"}


def feature_columns(feats: pd.DataFrame) -> list[str]:
    return [c for c in feats.columns if c not in FEATURE_EXCLUDE]


def train_model(X: pd.DataFrame, y: pd.Series, seed: int = SEED) -> HistGradientBoostingClassifier:
    cat = [c == "machine_type_code" for c in X.columns]
    model = HistGradientBoostingClassifier(
        learning_rate=0.05, max_iter=300, max_leaf_nodes=31, min_samples_leaf=50, l2_regularization=1.0,
        class_weight="balanced", categorical_features=cat, early_stopping=False, random_state=seed)
    model.fit(X, y)
    return model


def best_f1_threshold(y_true, scores) -> float:
    p, r, th = precision_recall_curve(y_true, scores)
    f1 = 2 * p * r / np.clip(p + r, 1e-12, None)
    i = int(np.nanargmax(f1[:-1]))
    return float(th[i])


def event_level_metrics(frame: pd.DataFrame, work_orders: pd.DataFrame, threshold: float, start, horizon_h=HORIZON_H):
    """For each failure in the window: was there an alert in the preceding horizon? Lead time of first alert."""
    corr = work_orders[work_orders["wo_type"] == "CORRECTIVE"].copy()
    corr["reported_ts"] = pd.to_datetime(corr["reported_ts"])
    corr = corr[corr["reported_ts"] >= pd.Timestamp(start) + pd.Timedelta(hours=horizon_h)]
    alerts = frame[frame["score"] >= threshold]
    by_m = {m: g["reading_ts"].to_numpy() for m, g in alerts.groupby("machine_id")}
    rows = []
    for r in corr.itertuples():
        a = by_m.get(r.machine_id, np.array([], dtype="datetime64[ns]"))
        lo = np.datetime64(r.reported_ts - pd.Timedelta(hours=horizon_h))
        hit = a[(a >= lo) & (a < np.datetime64(r.reported_ts))]
        lead = (np.datetime64(r.reported_ts) - hit.min()) / np.timedelta64(1, "h") if len(hit) else np.nan
        rows.append({"failure_mode": r.failure_mode, "detected": len(hit) > 0, "lead_h": lead})
    ev = pd.DataFrame(rows)
    if ev.empty:
        return {}
    precursor = ev[ev["failure_mode"] != "TRIP"]
    return {
        "failures_in_test": int(len(ev)),
        "event_recall_all": round(float(ev["detected"].mean()), 4),
        "event_recall_with_precursor": round(float(precursor["detected"].mean()), 4),
        "event_recall_sudden_trips": round(float(ev.loc[ev["failure_mode"] == "TRIP", "detected"].mean()), 4)
        if (ev["failure_mode"] == "TRIP").any() else None,
        "median_alert_lead_hours": round(float(ev["lead_h"].median()), 1),
        "by_mode_recall": {k: round(float(v), 3) for k, v in ev.groupby("failure_mode")["detected"].mean().items()},
    }


def run_predictive_maintenance(data_dir: Path = DATA_DIR) -> tuple[dict, pd.DataFrame]:
    sensors = load_sensors(data_dir)
    wo = pd.read_csv(data_dir / "fact_maintenance_work_order.csv")
    machines = pd.read_csv(data_dir / "dim_machine.csv")
    feats = build_features(sensors, wo, machines)
    feats["label"] = build_labels(feats, wo)
    feats = feats[feats["machine_state"] == "RUNNING"].reset_index(drop=True)
    tr, va, te = time_split(feats)
    cols = feature_columns(feats)
    model = train_model(feats.loc[tr, cols], feats.loc[tr, "label"])

    va_scores = model.predict_proba(feats.loc[va, cols])[:, 1]
    thr = best_f1_threshold(feats.loc[va, "label"], va_scores)
    te_frame = feats.loc[te, ["machine_id", "reading_ts", "label", "vibr_z_24v720"]].copy()
    te_frame["score"] = model.predict_proba(feats.loc[te, cols])[:, 1]
    y, s = te_frame["label"], te_frame["score"]
    pred = (s >= thr).astype(int)

    # baseline: vibration z-score rule, threshold also chosen on validation
    base_va = feats.loc[va, "vibr_z_24v720"].fillna(0)
    base_thr = best_f1_threshold(feats.loc[va, "label"], base_va)
    base_te = te_frame["vibr_z_24v720"].fillna(0)
    false_alerts = int(((pred == 1) & (y == 0)).sum())

    metrics = {
        "status": "measured on synthetic test set (Oct-Dec 2025), model never saw it during training/threshold selection",
        "label": f"failure (corrective WO) within next {HORIZON_H} h; scored on RUNNING hours only",
        "split": {"train": "2025-01-01..2025-07-29 (embargo 48h)", "validation": "2025-08-01..2025-09-28 (embargo 48h)",
                  "test": "2025-10-01..2025-12-31"},
        "rows": {"train": int(tr.sum()), "validation": int(va.sum()), "test": int(te.sum())},
        "positive_rate": {"train": round(float(feats.loc[tr, "label"].mean()), 4),
                          "test": round(float(y.mean()), 4)},
        "n_features": len(cols),
        "model": "HistGradientBoostingClassifier(class_weight='balanced')",
        "threshold_from_validation": round(thr, 4),
        "test_hourly": {
            "pr_auc": round(float(average_precision_score(y, s)), 4),
            "precision": round(float(precision_score(y, pred, zero_division=0)), 4),
            "recall": round(float(recall_score(y, pred)), 4),
            "f1": round(float(f1_score(y, pred)), 4),
            "false_alert_hours_per_1000_running_hours": round(1000 * false_alerts / len(y), 2),
        },
        "baseline_vibration_zscore_rule": {
            "pr_auc": round(float(average_precision_score(y, base_te)), 4),
            "precision": round(float(precision_score(y, (base_te >= base_thr).astype(int), zero_division=0)), 4),
            "recall": round(float(recall_score(y, (base_te >= base_thr).astype(int))), 4),
        },
        "test_event_level": event_level_metrics(te_frame, wo, thr, SPLITS["valid_end"]),
    }
    # latest risk per machine (AI Insights page)
    last = te_frame.sort_values("reading_ts").groupby("machine_id").tail(24)
    risk = last.groupby("machine_id")["score"].max().sort_values(ascending=False)
    metrics["top5_machines_by_risk_last_24_running_hours"] = {k: round(float(v), 4) for k, v in risk.head(5).items()}
    return metrics, te_frame


# ------------------------------------------------------------------ anomaly count (local analogue of KQL)
def robust_anomalies(sensors: pd.DataFrame, col: str = "vibration_mm_s", z: float = 4.0) -> int:
    run = sensors[sensors["machine_state"] == "RUNNING"]
    med = run.groupby("machine_id")[col].transform("median")
    mad = run.groupby("machine_id")[col].transform(lambda x: (x - x.median()).abs().median())
    rz = 0.6745 * (run[col] - med) / mad.replace(0, np.nan)
    return int((rz.abs() > z).sum())


# ------------------------------------------------------------------ forecast
def mape(actual, pred) -> float:
    a, p = np.asarray(actual, float), np.asarray(pred, float)
    m = a > 0
    return float(np.mean(np.abs(a[m] - p[m]) / a[m]))


def wape(actual, pred) -> float:
    a, p = np.asarray(actual, float), np.asarray(pred, float)
    return float(np.abs(a - p).sum() / np.abs(a).sum())


def daily_series(data_dir: Path = DATA_DIR) -> pd.DataFrame:
    prod = pd.read_csv(data_dir / "fact_production_shift.csv", parse_dates=["shift_date"])
    d = prod.groupby("shift_date").agg(good=("good_count", "sum"), planned_min=("planned_production_minutes", "sum"))
    idx = pd.date_range("2025-01-01", "2025-12-31", freq="D")
    d = d.reindex(idx).fillna(0.0)
    d.index.name = "date"
    return d


def run_forecast(data_dir: Path = DATA_DIR) -> dict:
    d = daily_series(data_dir)
    train, test = d[d.index < SPLITS["valid_end"]], d[d.index >= SPLITS["valid_end"]]
    res = {"target": "daily good units, all plants", "train": "2025-01-01..2025-09-30", "test": "2025-10-01..2025-12-31"}
    # seasonal naive
    sn = d["good"].shift(7).loc[test.index]
    res["seasonal_naive_t-7"] = {"mape": round(mape(test["good"], sn), 4), "wape": round(wape(test["good"], sn), 4)}
    # Holt-Winters
    try:
        from statsmodels.tsa.holtwinters import ExponentialSmoothing
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            hw = ExponentialSmoothing(train["good"], trend="add", damped_trend=True, seasonal="add",
                                      seasonal_periods=7).fit()
        f = np.clip(hw.forecast(len(test)).to_numpy(), 0, None)
        res["holt_winters_additive"] = {"mape": round(mape(test["good"], f), 4), "wape": round(wape(test["good"], f), 4)}
    except ImportError:
        res["holt_winters_additive"] = "statsmodels not installed - skipped"
    # regression on planned minutes (MPS) + day-of-week

    def design(x):
        X = pd.get_dummies(x.index.day_of_week, prefix="dow", drop_first=True).astype(float)
        X.index = x.index
        X["planned_min"] = x["planned_min"]
        X["scheduled"] = (x["planned_min"] > 0).astype(float)
        return X

    lr = LinearRegression().fit(design(train), train["good"])
    f = np.clip(lr.predict(design(test)), 0, None)
    f[test["planned_min"].to_numpy() == 0] = 0.0
    res["linear_regression_on_mps_plan"] = {"mape": round(mape(test["good"], f), 4), "wape": round(wape(test["good"], f), 4)}
    res["note"] = ("Holt-Winters cannot know the Christmas shutdown (Dec 24-31) in the test window; the MPS-conditioned "
                   "regression can, which is why production forecasts should be conditioned on the plan.")
    return res


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    pdm, te_frame = run_predictive_maintenance()
    pdm["anomalies_robust_z_gt4_vibration_running_hours"] = robust_anomalies(load_sensors())
    fc = run_forecast()
    out = {"predictive_maintenance": pdm, "production_forecast": fc}
    (OUT_DIR / "model_metrics.json").write_text(json.dumps(out, indent=2, default=str))
    te_frame.sort_values("score", ascending=False).head(200).to_csv(OUT_DIR / "top_risk_hours_test.csv", index=False)
    print(json.dumps(out, indent=2, default=str))


if __name__ == "__main__":
    main()
