"""
Collect the measured demo numbers (OEE, reliability, SQL KPIs, ML + forecast metrics) into
dashboard-screenshots/metrics.json - the single source the README "Demo Results" and the dashboard
mock-ups are written from. Run after generate_data.py, oee.py, predictive_maintenance.py and run_sql.py.

Usage:
    python python/export_dashboard_metrics.py
"""
from __future__ import annotations

import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
OUT = REPO_ROOT / "python" / "outputs"
TARGET = REPO_ROOT / "dashboard-screenshots" / "metrics.json"


def _load(name: str) -> dict:
    return json.loads((OUT / name).read_text())


def build() -> dict:
    oee = _load("oee_summary.json")
    ml = _load("model_metrics.json")
    sql = _load("sql_results.json")
    manifest = json.loads((REPO_ROOT / "sample-data" / "generation_manifest.json").read_text())
    k = sql["kpis"]
    pdm, fc = ml["predictive_maintenance"], ml["production_forecast"]
    return {
        "status": "measured",
        "note": "All values computed locally by the demo code on synthetic data (seed 42, calendar 2025). "
                "Not client or production results.",
        "data": {"seed": manifest["seed"], "days": manifest["days"], "row_counts": manifest["row_counts"],
                 "failures_simulated": manifest["failures_simulated"],
                 "failures_averted_by_pm": manifest["failures_averted_by_pm"]},
        "page_1_executive_overview": {
            "oee": oee["overall"], "teep": oee["teep"], "by_plant": oee["by_plant"],
            "schedule_adherence": oee["schedule_adherence"],
            "naive_average_of_row_oee_for_comparison": oee["naive_average_of_row_oee"],
        },
        "page_2_operational_analytics": {
            "by_shift": oee["by_shift"], "best_line": oee["best_line"], "worst_line": oee["worst_line"],
            "reliability": oee["reliability"], "mtbf_mttr_by_plant": k["mtbf_mttr_by_plant"]["rows"],
            "downtime_pareto_top5": oee["downtime_pareto_top5"],
            "loss_minutes": oee["overall_minutes"],
        },
        "page_3_financial_analytics": {
            "cost_of_losses_by_plant": k["cost_of_losses_total"]["rows"],
            "scrap_rate_by_product": k["scrap_rate_by_product"]["rows"],
        },
        "page_4_trend_analysis": {"monthly_production_trend": k["monthly_production_trend"]["rows"]},
        "page_5_forecasting": {
            "production_forecast": fc,
            "inventory_days_of_supply_by_plant": k["inventory_days_of_supply_by_plant"]["rows"],
            "supplier_otif": k["supplier_otif"]["rows"],
        },
        "page_6_ai_insights": {
            "predictive_maintenance_test_hourly": pdm["test_hourly"],
            "baseline_vibration_zscore_rule": pdm["baseline_vibration_zscore_rule"],
            "test_event_level": pdm["test_event_level"],
            "threshold_from_validation": pdm["threshold_from_validation"],
            "top5_machines_by_risk": pdm["top5_machines_by_risk_last_24_running_hours"],
            "robust_vibration_anomalies": pdm.get("anomalies_robust_z_gt4_vibration_running_hours"),
        },
        "sql_local_duckdb": {"load_seconds": sql["load_seconds"],
                             "query_ms": {n: v["ms"] for n, v in k.items()},
                             "dq": [{"check": c["check"], "severity": c["severity"], "status": c["status"],
                                     "failed_rows": c["failed_rows"]} for c in sql["dq"]]},
    }


def main() -> None:
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    TARGET.write_text(json.dumps(build(), indent=2))
    print(f"wrote {TARGET}")


if __name__ == "__main__":
    main()
