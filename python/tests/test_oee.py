"""Hand-computed OEE / reliability cases."""
import math

import pandas as pd
import pytest

import oee


def test_textbook_shift_example():
    # 480 min shift, 2 x 15 min breaks + 30 min meal -> PPT 420 min; 47 min downtime -> run 373 min
    # ideal rate 60 ppm -> ideal CT 1 s; 19,271 total, 423 rejects -> 18,848 good
    ppt, run = 420.0, 373.0
    a = oee.availability(run, ppt)
    p = oee.performance(1.0, 19271, run * 60)
    q = oee.quality(18848, 19271)
    assert a == pytest.approx(373 / 420)                     # 0.888095
    assert p == pytest.approx(19271 / 22380)                  # 0.861081
    assert q == pytest.approx(18848 / 19271)                  # 0.978050
    assert oee.oee(a, p, q) == pytest.approx(0.747937, abs=1e-6)
    # identity: A x P x Q == good x ideal CT / PPT
    assert oee.oee(a, p, q) == pytest.approx(oee.oee_simple(18848, 1.0, ppt * 60))


def _rows():
    # shift 1: perfect 400 min; shift 2: short, poor shift (100 min PPT)
    return pd.DataFrame([
        {"planned_production_minutes": 400, "run_minutes": 400, "ideal_cycle_time_sec": 60, "total_count": 400, "good_count": 400},
        {"planned_production_minutes": 100, "run_minutes": 50, "ideal_cycle_time_sec": 60, "total_count": 25, "good_count": 20},
    ])


def test_aggregation_is_ratio_of_sums_not_average():
    df = _rows()
    g = oee.aggregate_oee(df).iloc[0]
    # fully productive = (400*60 + 20*60)/60 = 420 min over 500 min PPT
    assert g["oee"] == pytest.approx(420 / 500)               # 0.84
    assert g["availability"] == pytest.approx(450 / 500)      # 0.90
    assert g["performance"] == pytest.approx(425 / 450)       # ideal run 425 min / run 450
    assert g["quality"] == pytest.approx(420 / 425)
    # the anti-pattern averages 1.0 and 0.2
    assert oee.naive_average_oee(df) == pytest.approx(0.60)


def test_identity_holds_for_mixed_products():
    df = pd.DataFrame([
        {"planned_production_minutes": 450, "run_minutes": 400, "ideal_cycle_time_sec": 2.0, "total_count": 10000, "good_count": 9700},
        {"planned_production_minutes": 450, "run_minutes": 420, "ideal_cycle_time_sec": 70.0, "total_count": 300, "good_count": 290},
    ])
    g = oee.aggregate_oee(df).iloc[0]
    assert g["availability"] * g["performance"] * g["quality"] == pytest.approx(g["oee"])
    # time-weighted quality differs from count-based quality when cycle times differ
    count_q = (9700 + 290) / (10000 + 300)
    assert not math.isclose(g["quality"], count_q, rel_tol=1e-4)


def test_loss_tree_minutes_sum_to_ppt():
    g = oee.aggregate_oee(_rows()).iloc[0]
    total = g["availability_loss_min"] + g["performance_loss_min"] + g["quality_loss_min"] + g["fully_productive_minutes"]
    assert total == pytest.approx(g["planned_production_minutes"])


def test_zero_planned_time_is_nan_not_error():
    assert math.isnan(oee.availability(0, 0))
    df = pd.DataFrame([{"planned_production_minutes": 0, "run_minutes": 0, "ideal_cycle_time_sec": 10,
                        "total_count": 0, "good_count": 0}])
    assert math.isnan(oee.aggregate_oee(df).iloc[0]["oee"])


def test_performance_over_100_is_flagged_not_capped():
    df = pd.DataFrame([
        {"planned_production_minutes": 450, "run_minutes": 400, "ideal_cycle_time_sec": 60, "total_count": 450, "good_count": 450},
        {"planned_production_minutes": 450, "run_minutes": 400, "ideal_cycle_time_sec": 60, "total_count": 380, "good_count": 375},
    ])
    out = oee.performance_outliers(df)
    assert len(out) == 1 and out.iloc[0]["total_count"] == 450


def test_teep():
    # OEE 0.75, 7,200 min PPT in a 10,080 min week
    assert oee.teep(0.75, 7200, 10080) == pytest.approx(0.75 * 7200 / 10080)


def test_mtbf_mttr_inherent_availability():
    assert oee.mtbf(1000, 4) == 250
    assert oee.mttr([30, 60, 90]) == 60
    assert oee.inherent_availability(250, 50) == pytest.approx(250 / 300)
    assert math.isnan(oee.mtbf(1000, 0))


def test_schedule_adherence_overproduction_does_not_offset():
    assert oee.schedule_adherence([100, 100], [120, 80]) == pytest.approx(0.9)


def test_reliability_kpis_from_tables():
    prod = pd.DataFrame({"machine_id": ["M1", "M1", "M2"], "run_minutes": [600, 600, 1200]})
    wo = pd.DataFrame({"wo_id": ["W1", "W2", "W3"], "machine_id": ["M1", "M1", "M2"],
                       "wo_type": ["CORRECTIVE", "PREVENTIVE", "CORRECTIVE"], "downtime_minutes": [120, 60, 240]})
    r = oee.reliability_kpis(prod, wo, by="machine_id")
    assert r.loc["M1", "mtbf_hours"] == pytest.approx(20.0)   # 1200 min / 1 failure
    assert r.loc["M1", "mttr_hours"] == pytest.approx(2.0)    # PM work orders excluded
    total = oee.reliability_kpis(prod, wo).iloc[0]
    assert total["mtbf_hours"] == pytest.approx(40 / 2)


def test_downtime_pareto_excludes_planned_and_is_cumulative():
    reasons = pd.DataFrame({"reason_code": ["A", "B", "PM"], "level2_category": ["x", "y", "z"],
                            "level3_reason": ["a", "b", "pm"], "oee_treatment": ["AVAILABILITY", "AVAILABILITY", "EXCLUDED"]})
    dt = pd.DataFrame({"reason_code": ["A", "B", "B", "PM"], "duration_minutes": [10, 20, 10, 500]})
    p = oee.downtime_pareto(dt, reasons)
    assert list(p["reason_code"]) == ["B", "A"]
    assert p["cumulative_share"].iloc[-1] == pytest.approx(1.0)
    assert p["share"].iloc[0] == pytest.approx(0.75)


def test_full_dataset_kpis_are_physical(full_dataset):
    s = oee.run(full_dataset, full_dataset.parent / "python" / "outputs")
    for k in ["availability", "performance", "quality", "oee"]:
        assert 0 < s["overall"][k] <= 1
    assert s["performance_outlier_rows"] == 0
