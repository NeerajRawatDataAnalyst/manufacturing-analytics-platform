"""
OEE and reliability KPI library + CLI.

Definitions (Nakajima / TPM, time-based loss tree)
-------------------------------------------------
    Calendar time          = 24 h x days                                   (TEEP denominator)
    Planned production time (PPT) = shift time - planned stops
                               planned stops = reason codes with oee_treatment = EXCLUDED
                               (breaks, preventive maintenance in the plan, shutdowns)
    Run time               = PPT - unplanned stops (failures, changeovers, shortages, jams >= 5 min ...)
    Ideal run time         = sum(total_count x ideal_cycle_time)           ("net run time")
    Fully productive time  = sum(good_count x ideal_cycle_time)

    Availability = Run time / PPT
    Performance  = Ideal run time / Run time          (small stops < 5 min + slow cycles)
    Quality      = Fully productive time / Ideal run time
    OEE          = Availability x Performance x Quality = Fully productive time / PPT
    TEEP         = OEE x Utilisation, Utilisation = PPT / Calendar time

Quality is time-weighted (good x ideal CT / total x ideal CT). For a single product it is
identical to good/total; for mixed products it keeps the A x P x Q identity exact and does not let
one scrapped 2-second sachet weigh the same as one scrapped 70-second pump housing.
Count-based scrap rate is reported separately.

Aggregation rule: every KPI is a ratio of SUMS over the base grain (machine x shift).
Never average shift- or machine-level percentages - that weights a 30-minute shift the same as a
450-minute shift (see naive_average_oee for the anti-pattern, used only in tests/docs).

Usage:
    python python/oee.py                       # prints plant / line / shift OEE and writes outputs/oee_summary.json
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Iterable

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = REPO_ROOT / "sample-data"
OUT_DIR = REPO_ROOT / "python" / "outputs"


def _div(n: float, d: float) -> float:
    return float(n) / float(d) if d else float("nan")


# ------------------------------------------------------------------ scalar definitions
def availability(run_time: float, planned_production_time: float) -> float:
    return _div(run_time, planned_production_time)


def performance(ideal_cycle_time: float, total_count: float, run_time: float) -> float:
    """ideal_cycle_time and run_time must be in the same unit (e.g. both seconds)."""
    return _div(ideal_cycle_time * total_count, run_time)


def quality(good_count: float, total_count: float) -> float:
    return _div(good_count, total_count)


def oee(availability_: float, performance_: float, quality_: float) -> float:
    return availability_ * performance_ * quality_


def oee_simple(good_count: float, ideal_cycle_time: float, planned_production_time: float) -> float:
    """OEE = (good count x ideal cycle time) / planned production time (same time unit)."""
    return _div(good_count * ideal_cycle_time, planned_production_time)


def teep(oee_: float, planned_production_time: float, calendar_time: float) -> float:
    return oee_ * _div(planned_production_time, calendar_time)


def mtbf(operating_time: float, failures: int) -> float:
    """Mean time between failures = operating (run) time / number of failures."""
    return _div(operating_time, failures)


def mttr(repair_durations: Iterable[float]) -> float:
    """Mean time to repair = total corrective downtime / number of repairs."""
    vals = list(repair_durations)
    return _div(sum(vals), len(vals))


def inherent_availability(mtbf_: float, mttr_: float) -> float:
    return _div(mtbf_, mtbf_ + mttr_)


def schedule_adherence(planned_qty: Iterable[float], actual_qty: Iterable[float]) -> float:
    """Volume schedule adherence: sum(min(actual, plan)) / sum(plan) - over-production never offsets a miss."""
    p = np.asarray(list(planned_qty), dtype=float)
    a = np.asarray(list(actual_qty), dtype=float)
    return _div(np.minimum(a, p).sum(), p.sum())


# ------------------------------------------------------------------ DataFrame aggregation
REQUIRED = ["planned_production_minutes", "run_minutes", "ideal_cycle_time_sec", "total_count", "good_count"]


def add_time_columns(df: pd.DataFrame) -> pd.DataFrame:
    missing = [c for c in REQUIRED if c not in df.columns]
    if missing:
        raise ValueError(f"missing columns: {missing}")
    out = df.copy()
    out["ideal_run_minutes"] = out["total_count"] * out["ideal_cycle_time_sec"] / 60.0
    out["fully_productive_minutes"] = out["good_count"] * out["ideal_cycle_time_sec"] / 60.0
    return out


def aggregate_oee(df: pd.DataFrame, by: list[str] | None = None) -> pd.DataFrame:
    """Correct (ratio-of-sums) OEE at any grain."""
    t = add_time_columns(df)
    cols = ["planned_production_minutes", "run_minutes", "ideal_run_minutes", "fully_productive_minutes",
            "total_count", "good_count"]
    g = t.groupby(by)[cols].sum() if by else t[cols].sum().to_frame().T
    ppt = g["planned_production_minutes"].replace(0, np.nan)
    run = g["run_minutes"].replace(0, np.nan)
    ideal = g["ideal_run_minutes"].replace(0, np.nan)
    g["availability"] = g["run_minutes"] / ppt
    g["performance"] = g["ideal_run_minutes"] / run
    g["quality"] = g["fully_productive_minutes"] / ideal
    g["oee"] = g["fully_productive_minutes"] / ppt
    g["scrap_rate"] = 1 - g["good_count"] / g["total_count"].replace(0, np.nan)
    # loss tree in minutes
    g["availability_loss_min"] = g["planned_production_minutes"] - g["run_minutes"]
    g["performance_loss_min"] = g["run_minutes"] - g["ideal_run_minutes"]
    g["quality_loss_min"] = g["ideal_run_minutes"] - g["fully_productive_minutes"]
    return g


def naive_average_oee(df: pd.DataFrame) -> float:
    """ANTI-PATTERN (for comparison only): mean of row-level OEE percentages."""
    t = add_time_columns(df)
    row = t["fully_productive_minutes"] / t["planned_production_minutes"].replace(0, np.nan)
    return float(row.mean())


def performance_outliers(df: pd.DataFrame, tolerance: float = 0.02) -> pd.DataFrame:
    """Rows where performance > 100% (+tolerance): the ideal cycle time master data is wrong, or counts are
    double-booked. Never cap silently - route to data quality."""
    t = add_time_columns(df)
    perf = t["ideal_run_minutes"] / t["run_minutes"].replace(0, np.nan)
    return t[perf > 1 + tolerance]


def reliability_kpis(production: pd.DataFrame, work_orders: pd.DataFrame, by: str | None = None) -> pd.DataFrame:
    """MTBF (run hours / failures) and MTTR (hours) from MES run time + CMMS corrective work orders."""
    corr = work_orders[work_orders["wo_type"] == "CORRECTIVE"]
    if by:
        run = production.groupby(by)["run_minutes"].sum()
        f = corr.groupby(by).agg(failures=("wo_id", "count"), repair_min=("downtime_minutes", "sum"))
        r = pd.concat([run, f], axis=1).fillna({"failures": 0, "repair_min": 0})
    else:
        r = pd.DataFrame({"run_minutes": [production["run_minutes"].sum()], "failures": [len(corr)],
                          "repair_min": [corr["downtime_minutes"].sum()]})
    r["mtbf_hours"] = r["run_minutes"] / 60 / r["failures"].replace(0, np.nan)
    r["mttr_hours"] = r["repair_min"] / 60 / r["failures"].replace(0, np.nan)
    return r


def downtime_pareto(downtime: pd.DataFrame, reasons: pd.DataFrame) -> pd.DataFrame:
    d = downtime.merge(reasons, on="reason_code", how="left")
    d = d[d["oee_treatment"] == "AVAILABILITY"]
    p = d.groupby(["reason_code", "level2_category", "level3_reason"])["duration_minutes"].sum() \
        .sort_values(ascending=False).reset_index()
    p["share"] = p["duration_minutes"] / p["duration_minutes"].sum()
    p["cumulative_share"] = p["share"].cumsum()
    return p


# ------------------------------------------------------------------ CLI
def _r(x: float, n: int = 4):
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else round(float(x), n)


def run(data_dir: Path = DATA_DIR, out_dir: Path = OUT_DIR) -> dict:
    prod = pd.read_csv(data_dir / "fact_production_shift.csv")
    dt = pd.read_csv(data_dir / "fact_downtime_event.csv")
    wo = pd.read_csv(data_dir / "fact_maintenance_work_order.csv")
    reasons = pd.read_csv(data_dir / "dim_reason_code.csv")
    days = prod["shift_date"].nunique()

    total = aggregate_oee(prod).iloc[0]
    plants = aggregate_oee(prod, ["plant_id"])
    lines = aggregate_oee(prod, ["line_id"])
    shifts = aggregate_oee(prod, ["shift_code"])
    calendar_min = 365 * 24 * 60 * prod["machine_id"].nunique()
    pm_as_loss = prod.assign(planned_production_minutes=prod["planned_production_minutes"] + prod["planned_maint_minutes"])
    rel = reliability_kpis(prod, wo).iloc[0]
    pareto = downtime_pareto(dt, reasons)

    summary = {
        "status": "measured on synthetic sample-data",
        "grain": "machine x shift, aggregated as ratio of sums",
        "shift_days_with_production": int(days),
        "overall": {k: _r(total[k]) for k in ["availability", "performance", "quality", "oee", "scrap_rate"]},
        "overall_minutes": {k: _r(total[k], 0) for k in ["planned_production_minutes", "run_minutes",
                                                        "ideal_run_minutes", "fully_productive_minutes",
                                                        "availability_loss_min", "performance_loss_min",
                                                        "quality_loss_min"]},
        "teep": _r(teep(total["oee"], total["planned_production_minutes"], calendar_min)),
        "naive_average_of_row_oee": _r(naive_average_oee(prod)),
        "oee_if_pm_counted_as_availability_loss": _r(aggregate_oee(pm_as_loss).iloc[0]["oee"]),
        "by_plant": {i: {k: _r(r[k]) for k in ["availability", "performance", "quality", "oee"]} for i, r in plants.iterrows()},
        "by_shift": {i: {k: _r(r[k]) for k in ["availability", "performance", "quality", "oee"]} for i, r in shifts.iterrows()},
        "best_line": {"line_id": lines["oee"].idxmax(), "oee": _r(lines["oee"].max())},
        "worst_line": {"line_id": lines["oee"].idxmin(), "oee": _r(lines["oee"].min())},
        "reliability": {"failures": int(rel["failures"]), "mtbf_run_hours": _r(rel["mtbf_hours"], 1),
                        "mttr_hours": _r(rel["mttr_hours"], 2)},
        "schedule_adherence": _r(schedule_adherence(prod["planned_qty"], prod["good_count"])),
        "performance_outlier_rows": int(len(performance_outliers(prod))),
        "downtime_pareto_top5": [
            {"reason_code": r.reason_code, "reason": r.level3_reason, "minutes": round(r.duration_minutes),
             "cumulative_share": round(r.cumulative_share, 4)} for r in pareto.head(5).itertuples()],
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "oee_summary.json").write_text(json.dumps(summary, indent=2))
    return summary


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
