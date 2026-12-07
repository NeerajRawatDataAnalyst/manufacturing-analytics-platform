"""
Deterministic synthetic manufacturing data generator.

Simulates 3 plants / 12 lines / 40 machines for 12 months (calendar 2025):

* MES   -> fact_production_shift.csv   (machine x shift: planned/run time, counts, ideal CT, plan qty)
           fact_downtime_event.csv     (reason-coded stops, split at shift boundaries)
* SCADA -> sensor_hourly/plant=Px/part-0.parquet (hourly vibration / temperature / pressure / current)
* CMMS  -> fact_maintenance_work_order.csv (corrective + preventive work orders)
* ERP   -> fact_inventory_snapshot.csv (daily, plant x material), fact_supplier_delivery.csv
* Dims  -> dim_*.csv

Design properties (so downstream analytics have something real to find):
* Failures are sampled from a Weibull time-to-failure on *scheduled* hours and, except for
  "sudden trips" (~20%), are preceded by a degradation ramp of 1.5-12.5 days whose sensor
  signature depends on the failure mode (bearing -> vibration + temperature, fluid power ->
  pressure drop, electrical -> current rise + spikes).
* Some degradations are caught by preventive maintenance (failure averted) and some benign
  vibration episodes resolve on their own (realistic false-positive pressure on the model).
* Degradation also costs speed (performance loss) and yield (quality loss) before the failure.
* Late supplier deliveries can drive stockouts, which surface as material-shortage downtime.
* MES unplanned-stop minutes reconcile exactly with the downtime-event table (DQ rule).

Sensor data is stored as Parquet (one file per plant) at hourly grain to keep the repository
under 20 MB; a one-week CSV extract is written for quick inspection.

Usage:
    python python/generate_data.py                  # full year -> sample-data/
    python python/generate_data.py --days 28 --out tmp/sample
"""
from __future__ import annotations

import argparse
import json
import math
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

SEED = 42
START_DATE = date(2025, 1, 1)
START_TS = pd.Timestamp("2025-01-01 00:00:00")
SHIFT_START_HOUR = {"A": 6, "B": 14, "C": 22}
SHIFT_MIN = 480
BREAK_MIN = 30
PLAN_FACTOR = 0.80  # MPS loads ideal capacity at 80% (planning OEE assumption)

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = REPO_ROOT / "sample-data"

# --------------------------------------------------------------------------------------
# Master data
# --------------------------------------------------------------------------------------
PLANTS = [
    {"plant_id": "P1", "plant_name": "Plant 1 - Precision Machining", "region": "North",
     "shift_pattern": "3x8 Mon-Fri + 2x8 Sat"},
    {"plant_id": "P2", "plant_name": "Plant 2 - Stamping & Assembly", "region": "Central",
     "shift_pattern": "3x8 Mon-Fri + 2x8 Sat"},
    {"plant_id": "P3", "plant_name": "Plant 3 - Packaging", "region": "South",
     "shift_pattern": "2x8 Mon-Fri"},
]
# weekday (Mon=0) -> shifts scheduled
SHIFT_PATTERN = {
    "P1": {0: "ABC", 1: "ABC", 2: "ABC", 3: "ABC", 4: "ABC", 5: "AB"},
    "P2": {0: "ABC", 1: "ABC", 2: "ABC", 3: "ABC", 4: "ABC", 5: "AB"},
    "P3": {0: "AB", 1: "AB", 2: "AB", 3: "AB", 4: "AB"},
}
SHUTDOWN_DATES = {date(2025, 1, 1)} | {date(2025, 7, 28) + timedelta(days=i) for i in range(5)} \
    | {date(2025, 12, 24) + timedelta(days=i) for i in range(8)}

LINE_LAYOUT = [  # line_id, plant_id, line_name, machines
    ("L01", "P1", "Machining Cell 1", 4), ("L02", "P1", "Machining Cell 2", 4),
    ("L03", "P1", "Turning Cell", 3), ("L04", "P1", "Press & Finish Cell", 3),
    ("L05", "P2", "Stamping Line 1", 4), ("L06", "P2", "Stamping Line 2", 3),
    ("L07", "P2", "Weld Cell", 3), ("L08", "P2", "Final Assembly", 3),
    ("L09", "P3", "Pack Line 1", 4), ("L10", "P3", "Pack Line 2", 3),
    ("L11", "P3", "Pack Line 3", 3), ("L12", "P3", "Pack Line 4", 3),
]
LINE_TYPES = {
    "L01": ["CNC_MILL"], "L02": ["CNC_MILL"], "L03": ["CNC_LATHE"], "L04": ["HYD_PRESS", "CNC_MILL"],
    "L05": ["HYD_PRESS"], "L06": ["HYD_PRESS"], "L07": ["WELD_ROBOT"], "L08": ["ASSEMBLY_CELL"],
    "L09": ["FORM_FILL_SEAL"], "L10": ["FORM_FILL_SEAL", "CARTONER"], "L11": ["CARTONER"],
    "L12": ["CASE_PACKER", "CARTONER"],
}
# ideal cycle time (s/unit), vibration (mm/s RMS), temperature (C), pressure (bar), current (A)
MACHINE_TYPES = {
    "CNC_MILL":       dict(ct=(55, 75), vib=(1.8, 2.6), temp=(46, 56), press=(6.0, 6.6), cur=(18, 26),
                           modes={"BEARING": .50, "ELECTRICAL": .30, "FLUID": .20}),
    "CNC_LATHE":      dict(ct=(40, 60), vib=(1.6, 2.4), temp=(44, 54), press=(6.0, 6.6), cur=(16, 24),
                           modes={"BEARING": .55, "ELECTRICAL": .35, "FLUID": .10}),
    "HYD_PRESS":      dict(ct=(8, 14), vib=(2.5, 3.5), temp=(48, 58), press=(150, 180), cur=(35, 50),
                           modes={"FLUID": .55, "BEARING": .25, "ELECTRICAL": .20}),
    "WELD_ROBOT":     dict(ct=(25, 40), vib=(0.8, 1.4), temp=(40, 50), press=(5.8, 6.4), cur=(30, 45),
                           modes={"ELECTRICAL": .55, "BEARING": .30, "FLUID": .15}),
    "ASSEMBLY_CELL":  dict(ct=(30, 45), vib=(1.0, 1.6), temp=(34, 42), press=(5.8, 6.4), cur=(8, 14),
                           modes={"ELECTRICAL": .40, "BEARING": .40, "FLUID": .20}),
    "FORM_FILL_SEAL": dict(ct=(1.6, 2.4), vib=(2.0, 3.0), temp=(58, 70), press=(5.8, 6.6), cur=(12, 20),
                           modes={"BEARING": .45, "ELECTRICAL": .35, "FLUID": .20}),
    "CARTONER":       dict(ct=(2.0, 3.0), vib=(1.5, 2.3), temp=(36, 44), press=(5.8, 6.6), cur=(8, 14),
                           modes={"BEARING": .40, "ELECTRICAL": .30, "FLUID": .30}),
    "CASE_PACKER":    dict(ct=(10, 15), vib=(1.4, 2.0), temp=(34, 42), press=(5.8, 6.6), cur=(10, 16),
                           modes={"BEARING": .35, "ELECTRICAL": .35, "FLUID": .30}),
}
FAILURE_MODE_REASON = {"BEARING": "UP-EQ-BRG", "FLUID": "UP-EQ-FLD", "ELECTRICAL": "UP-EQ-ELE", "TRIP": "UP-EQ-TRP"}
LEAD_HOURS = {"BEARING": (120, 300), "FLUID": (72, 200), "ELECTRICAL": (36, 120)}
REPAIR_MEDIAN_MIN = {"BEARING": 360, "FLUID": 240, "ELECTRICAL": 150, "TRIP": 45}
PARTS_COST = {"BEARING": (800, 3500), "FLUID": (300, 2200), "ELECTRICAL": (400, 4000), "TRIP": (0, 150)}

PRODUCTS = {
    "P1": [("PRD-101", "Pump housing", 1.00, 38.0), ("PRD-102", "Drive shaft", 0.85, 22.0),
           ("PRD-103", "Valve body", 1.15, 45.0), ("PRD-104", "Mounting flange", 0.75, 12.5)],
    "P2": [("PRD-201", "Bracket assembly", 1.00, 9.5), ("PRD-202", "Cross member", 1.20, 18.0),
           ("PRD-203", "Seat frame", 1.10, 24.0), ("PRD-204", "Heat shield", 0.80, 6.0)],
    "P3": [("PRD-301", "Pouch 250g", 1.00, 0.42), ("PRD-302", "Pouch 500g", 1.15, 0.71),
           ("PRD-303", "Carton 12-pack", 1.25, 0.95), ("PRD-304", "Sachet 50g", 0.80, 0.18)],
}
CAMPAIGN_SHIFTS = {"P1": (3, 9), "P2": (2, 7), "P3": (1, 4)}
CHANGEOVER_MIN = {"P1": (45, 90), "P2": (30, 75), "P3": (15, 35)}
DOWNTIME_COST_PER_HOUR = {"P1": (2400, 3600), "P2": (3000, 4500), "P3": (1500, 2500)}

REASON_CODES = [
    # code, level1, level2, level3, oee_treatment, six_big_loss (modern), traditional_loss, is_failure
    ("PL-BRK", "Planned", "Scheduled Break", "Shift break / meal", "EXCLUDED", "Schedule Loss", "Not an OEE loss", False),
    ("PL-PM", "Planned", "Planned Maintenance", "Preventive maintenance (in production plan)", "EXCLUDED", "Schedule Loss", "Not an OEE loss", False),
    ("PL-SHD", "Planned", "Plant Shutdown", "Holiday / planned shutdown", "EXCLUDED", "Schedule Loss", "Not an OEE loss", False),
    ("UP-EQ-BRG", "Unplanned", "Equipment Failure", "Bearing / spindle failure", "AVAILABILITY", "Unplanned Stops", "Breakdowns", True),
    ("UP-EQ-FLD", "Unplanned", "Equipment Failure", "Hydraulic / pneumatic pressure loss", "AVAILABILITY", "Unplanned Stops", "Breakdowns", True),
    ("UP-EQ-ELE", "Unplanned", "Equipment Failure", "Motor / drive electrical fault", "AVAILABILITY", "Unplanned Stops", "Breakdowns", True),
    ("UP-EQ-TRP", "Unplanned", "Equipment Failure", "Control trip / sudden stop", "AVAILABILITY", "Unplanned Stops", "Breakdowns", True),
    ("UP-SU-CHG", "Unplanned", "Setup & Adjustment", "Product changeover", "AVAILABILITY", "Planned Stops", "Setup & Adjustments", False),
    ("UP-SU-ADJ", "Unplanned", "Setup & Adjustment", "Tooling adjustment / first-off approval", "AVAILABILITY", "Planned Stops", "Setup & Adjustments", False),
    ("UP-MS-JAM", "Unplanned", "Minor Stoppage", "Jam / misfeed cleared (>= 5 min)", "AVAILABILITY", "Unplanned Stops", "Idling & Minor Stops", False),
    ("UP-MT-SHT", "Unplanned", "Material", "Material shortage (starved)", "AVAILABILITY", "Unplanned Stops", "Breakdowns", False),
    ("UP-OP-ABS", "Unplanned", "Operator", "Operator unavailable", "AVAILABILITY", "Unplanned Stops", "Breakdowns", False),
    ("UP-QA-HLD", "Unplanned", "Quality", "Quality hold / inspection", "AVAILABILITY", "Unplanned Stops", "Breakdowns", False),
]

SUPPLIERS = [  # supplier_id, name, lead_mean_days, on_time_prob, max_late_days, in_full_prob
    ("SUP-01", "Supplier 01 (Castings)", 14, 0.92, 6, 0.97),
    ("SUP-02", "Supplier 02 (Bar Stock)", 10, 0.95, 4, 0.98),
    ("SUP-03", "Supplier 03 (Coil Steel)", 12, 0.90, 7, 0.96),
    ("SUP-04", "Supplier 04 (Fasteners)", 7, 0.96, 3, 0.99),
    ("SUP-05", "Supplier 05 (Film & Laminate)", 9, 0.88, 6, 0.95),
    ("SUP-06", "Supplier 06 (Corrugated)", 5, 0.94, 3, 0.98),
    ("SUP-07", "Supplier 07 (Seals & Gaskets)", 11, 0.66, 12, 0.90),
    ("SUP-08", "Supplier 08 (Ingredients)", 6, 0.91, 4, 0.97),
]
MATERIALS = [  # material_id, plant, description, uom, supplier, qty per unit produced, unit_cost, safety_days
    ("MAT-1001", "P1", "Aluminium casting blank", "EA", "SUP-01", 0.60, 14.0, 4),
    ("MAT-1002", "P1", "Steel bar stock", "KG", "SUP-02", 0.90, 2.1, 3),
    ("MAT-1003", "P1", "O-ring kit", "EA", "SUP-07", 0.50, 0.8, 4),
    ("MAT-1004", "P1", "Cutting inserts", "EA", "SUP-04", 0.02, 9.5, 5),
    ("MAT-2001", "P2", "Coil steel 1.5mm", "KG", "SUP-03", 2.40, 1.1, 4),
    ("MAT-2002", "P2", "Weld wire", "KG", "SUP-04", 0.05, 4.2, 5),
    ("MAT-2003", "P2", "Gasket set", "EA", "SUP-07", 0.30, 1.6, 3),
    ("MAT-2004", "P2", "Fastener kit", "EA", "SUP-04", 1.00, 0.35, 4),
    ("MAT-3001", "P3", "Laminate film", "M2", "SUP-05", 0.035, 0.9, 4),
    ("MAT-3002", "P3", "Folding carton", "EA", "SUP-06", 0.083, 0.22, 3),
    ("MAT-3003", "P3", "Shipper case", "EA", "SUP-06", 0.007, 0.65, 3),
    ("MAT-3004", "P3", "Dry blend ingredient", "KG", "SUP-08", 0.30, 1.4, 4),
]


def _minutes(d: date, hour: int) -> int:
    return (d - START_DATE).days * 1440 + hour * 60


def _overlap(a0: float, a1: float, b0: float, b1: float) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


# --------------------------------------------------------------------------------------
# Calendar
# --------------------------------------------------------------------------------------
def build_shifts(days: int) -> dict[str, list[dict]]:
    shifts: dict[str, list[dict]] = {p["plant_id"]: [] for p in PLANTS}
    for i in range(days):
        d = START_DATE + timedelta(days=i)
        for pid, pattern in SHIFT_PATTERN.items():
            if d in SHUTDOWN_DATES:
                continue
            for code in pattern.get(d.weekday(), ""):
                s0 = _minutes(d, SHIFT_START_HOUR[code])
                shifts[pid].append({"shift_date": d, "day": i, "shift_code": code, "s0": s0, "s1": s0 + SHIFT_MIN})
    return shifts


def scheduled_mask(plant_shifts: list[dict], hours: int) -> np.ndarray:
    mask = np.zeros(hours, dtype=bool)
    for s in plant_shifts:
        h0, h1 = s["s0"] // 60, s["s1"] // 60
        mask[h0:min(h1, hours)] = True
    return mask


# --------------------------------------------------------------------------------------
# Master data builders
# --------------------------------------------------------------------------------------
def build_dimensions(seed: int):
    rng = np.random.default_rng([seed, 1])
    lines, machines = [], []
    m_idx = 0
    for line_id, pid, lname, n in LINE_LAYOUT:
        lo, hi = DOWNTIME_COST_PER_HOUR[pid]
        lines.append({"line_id": line_id, "plant_id": pid, "line_name": lname,
                      "downtime_cost_per_hour": float(round(rng.uniform(lo, hi), -1))})
        types = LINE_TYPES[line_id]
        for j in range(n):
            m_idx += 1
            mtype = types[j % len(types)]
            spec = MACHINE_TYPES[mtype]
            machines.append({
                "machine_id": f"M{m_idx:02d}", "line_id": line_id, "plant_id": pid,
                "machine_name": f"{mtype.replace('_', ' ').title()} {line_id}-{j + 1}",
                "machine_type": mtype,
                "criticality": "A" if j == 0 else ("B" if j == 1 else "C"),
                "install_year": int(rng.integers(2008, 2023)),
                "base_ideal_ct_sec": round(float(rng.uniform(*spec["ct"])), 2),
                "vib0": float(rng.uniform(*spec["vib"])), "temp0": float(rng.uniform(*spec["temp"])),
                "press0": float(rng.uniform(*spec["press"])), "cur0": float(rng.uniform(*spec["cur"])),
                "weibull_scale_h": float(rng.uniform(550, 1100)),
                "base_perf": float(rng.uniform(0.80, 0.92)),
                "base_scrap": float(rng.uniform(0.006, 0.025)),
            })
    products = []
    for pid, plist in PRODUCTS.items():
        for code, name, mult, cost in plist:
            products.append({"product_code": code, "plant_id": pid, "product_name": name,
                             "ct_multiplier": mult, "standard_cost": cost})
    return pd.DataFrame(lines), pd.DataFrame(machines), pd.DataFrame(products)


# --------------------------------------------------------------------------------------
# Machine reliability + sensor simulation (hourly)
# --------------------------------------------------------------------------------------
def simulate_machine(m: dict, k: int, mask: np.ndarray, plant_shifts: list[dict], hours: int, seed: int):
    rng = np.random.default_rng([seed, 100 + k])
    sched_idx = np.flatnonzero(mask)
    days = hours // 24

    # --- preventive maintenance plan: every 28 days on shift A, staggered by machine
    a_shift_by_day = {s["day"]: s for s in plant_shifts if s["shift_code"] == "A"}
    pms = []
    target = (k * 5) % 28
    while target < days:
        d = target
        while d < days and d not in a_shift_by_day:
            d += 1
        if d < days:
            s0 = a_shift_by_day[d]["s0"]
            dur = int(rng.integers(8, 17)) * 15  # 120-240 min
            pms.append({"start": s0, "end": s0 + dur, "finding": "NO_DEFECT"})
        target += 28

    # --- failure process
    modes = MACHINE_TYPES[m["machine_type"]]["modes"]
    mode_names, mode_p = list(modes), np.array(list(modes.values()))
    downs, windows = [], []  # windows: (onset_h, end_h, lead_h, mode)
    cursor = 0
    while True:
        pos = int(np.searchsorted(sched_idx, cursor))
        n = int(m["weibull_scale_h"] * rng.weibull(1.8)) + 24
        if pos + n >= len(sched_idx):
            break
        fh = int(sched_idx[pos + n])
        mode = "TRIP" if rng.random() < 0.20 else str(rng.choice(mode_names, p=mode_p))
        lead = int(rng.integers(*LEAD_HOURS[mode])) if mode != "TRIP" else 0
        onset = max(cursor, fh - lead)
        if mode != "TRIP":
            catch = [p for p in pms if onset + 0.25 * lead <= p["start"] / 60 < fh and p["finding"] == "NO_DEFECT"]
            if catch and rng.random() < 0.40:
                p = catch[0]
                p["finding"] = "DEFECT_CORRECTED"
                p["mode"] = mode
                windows.append((onset, int(p["start"] // 60), lead, mode, fh - lead))
                cursor = int(math.ceil(p["end"] / 60))
                continue
            windows.append((onset, fh, lead, mode, fh - lead))
        start = fh * 60 + int(rng.integers(0, 60))
        response = int(rng.integers(10, 46))
        repair = float(np.clip(rng.lognormal(math.log(REPAIR_MEDIAN_MIN[mode]), 0.45), 20, 900))
        end = start + response + int(round(repair))
        downs.append({"start": start, "end": end, "mode": mode, "response": response})
        cursor = int(math.ceil(end / 60))
    pms = [p for p in pms if not any(_overlap(p["start"], p["end"], dn["start"], dn["end"]) > 0 for dn in downs)]

    # --- state per hour
    state = np.where(mask, 1, 0).astype(np.int8)  # 0 idle, 1 running, 2 planned maint, 3 down
    for p in pms:
        state[p["start"] // 60: min(hours, (p["end"] + 59) // 60)] = 2
    for dn in downs:
        state[dn["start"] // 60: min(hours, (dn["end"] + 59) // 60)] = 3

    t = np.arange(hours)
    deg = {"BEARING": np.zeros(hours), "FLUID": np.zeros(hours), "ELECTRICAL": np.zeros(hours)}
    for onset, end, lead, mode, ref in windows:
        if end <= onset:
            continue
        seg = np.arange(onset, min(end, hours))
        expo = 1.5 if mode == "FLUID" else 2.0
        deg[mode][seg] = np.clip(((seg - ref) / lead), 0, 1) ** expo
    # benign vibration episodes (e.g. imbalance after tool change) that resolve without failure
    benign = np.zeros(hours)
    for _ in range(3):
        b0 = int(rng.integers(0, max(1, hours - 80)))
        benign[b0:b0 + int(rng.integers(24, 73))] = rng.uniform(0.5, 0.9)

    load = np.select([state == 1, state == 0, state == 2], [1.0, 0.3, 0.1], 0.05)
    load_r = np.select([state == 1, state == 0], [1.0, 0.3], 0.0)
    doy = t / 24.0
    hod = t % 24
    ambient = 21 + 6 * np.sin(2 * np.pi * (doy - 110) / 365) + 2 * np.sin(2 * np.pi * (hod - 9) / 24)
    wear = 1 + 0.04 * doy / 365
    dB, dF, dE = deg["BEARING"], deg["FLUID"], deg["ELECTRICAL"]

    vib = m["vib0"] * (0.25 + 0.75 * load) * wear * (1 + benign * load_r) \
        + m["vib0"] * load_r * (2.5 * dB + 0.5 * dF + 0.3 * dE)
    vib = vib * (1 + rng.normal(0, 0.06, hours))
    temp = ambient + (m["temp0"] - 21) * (0.3 + 0.7 * load) + load_r * (14 * dB + 12 * dE) + 8 * dF \
        + rng.normal(0, 0.8, hours)
    press = m["press0"] * (1 - 0.30 * dF) * rng.uniform(0.985, 1.0, hours) + rng.normal(0, 0.01 * m["press0"], hours)
    press = np.where(state == 3, m["press0"] * 0.2, np.where(state == 2, m["press0"] * 0.5, press))
    spikes = (rng.random(hours) < 0.15 * dE) * (dE > 0.3) * rng.uniform(0.3, 0.8, hours) * m["cur0"]
    cur = m["cur0"] * (0.15 + 0.85 * load) + load_r * m["cur0"] * (0.45 * dE + 0.15 * dB) + spikes * load_r \
        + rng.normal(0, 0.03 * m["cur0"], hours)
    cur = np.where(state == 3, 0.2 + np.abs(rng.normal(0, 0.05, hours)), cur)
    sensors = np.vstack([vib, temp, press, cur])
    # glitches (single-hour spikes) and dropouts
    for i in range(4):
        g = rng.random(hours) < 0.0015
        sensors[i, g] *= rng.uniform(2, 4, g.sum())
        sensors[i, rng.random(hours) < 0.003] = np.nan
    sensors[0] = np.round(sensors[0], 2)
    sensors[1] = np.round(sensors[1], 1)
    sensors[2] = np.round(sensors[2], 1 if m["press0"] > 50 else 2)
    sensors[3] = np.round(np.clip(sensors[3], 0, None), 1)

    state_names = np.array(["IDLE", "RUNNING", "PLANNED_MAINT", "DOWN"])
    sensor_df = pd.DataFrame({
        "reading_ts": START_TS + pd.to_timedelta(t, unit="h"),
        "machine_id": m["machine_id"],
        "machine_state": state_names[state],
        "vibration_mm_s": sensors[0].astype("float32"),
        "temperature_c": sensors[1].astype("float32"),
        "pressure_bar": sensors[2].astype("float32"),
        "motor_current_a": sensors[3].astype("float32"),
    })
    dsum = np.clip(dB + dF + dE, 0, 1)
    return {"downs": downs, "pms": pms, "dsum": dsum, "sensor_df": sensor_df}


# --------------------------------------------------------------------------------------
# Main generation
# --------------------------------------------------------------------------------------
def generate(out_dir: Path = DEFAULT_OUT, days: int = 365, seed: int = SEED, write_sensor: bool = True) -> dict:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    hours = days * 24
    dim_line, dim_machine, dim_product = build_dimensions(seed)
    shifts = build_shifts(days)
    masks = {pid: scheduled_mask(s, hours) for pid, s in shifts.items()}

    sims = {}
    for k, m in enumerate(dim_machine.to_dict("records")):
        sims[m["machine_id"]] = simulate_machine(m, k, masks[m["plant_id"]], shifts[m["plant_id"]], hours, seed)

    rng = np.random.default_rng([seed, 2])
    machines = dim_machine.to_dict("records")
    by_line = {lid: [m for m in machines if m["line_id"] == lid] for lid, *_ in LINE_LAYOUT}
    prod_by_plant = {pid: [p for p in dim_product.to_dict("records") if p["plant_id"] == pid] for pid in SHIFT_PATTERN}
    line_state = {lid: {"product": None, "remaining": 0} for lid in by_line}

    # nominal daily requirement per plant (used for ROP master data and shortage detection)
    nominal_units_shift = {pid: sum(450 * 60 / m["base_ideal_ct_sec"] * 0.80 for m in machines if m["plant_id"] == pid)
                           for pid in SHIFT_PATTERN}
    shifts_per_week = {pid: sum(len(v) for v in pat.values()) for pid, pat in SHIFT_PATTERN.items()}
    sup = {s[0]: s for s in SUPPLIERS}
    inv = {}
    for mat_id, pid, _, _, sup_id, bom, cost, safety in MATERIALS:
        daily = nominal_units_shift[pid] * shifts_per_week[pid] / 7 * bom
        lead = sup[sup_id][2]
        rop = daily * (lead + safety)
        oq = daily * 14
        inv[mat_id] = {"plant": pid, "bom": bom, "cost": cost, "sup": sup_id, "on_hand": rop + 0.5 * oq,
                       "rop": rop, "safety": daily * safety, "oq": oq, "open": []}

    prod_rows, dt_rows, inv_rows, po_rows = [], [], [], []
    shifts_by_day = {pid: {} for pid in shifts}
    for pid, sl in shifts.items():
        for s in sl:
            shifts_by_day[pid].setdefault(s["day"], []).append(s)
    event_seq = 0
    po_seq = 0

    for day in range(days):
        d = START_DATE + timedelta(days=day)
        for pid in SHIFT_PATTERN:
            mats = [mid for mid, v in inv.items() if v["plant"] == pid]
            received = {mid: 0.0 for mid in mats}
            # receive deliveries
            for mid in mats:
                still = []
                for po in inv[mid]["open"]:
                    if po["delivered_day"] == day:
                        inv[mid]["on_hand"] += po["qty_received"]
                        received[mid] += po["qty_received"]
                    else:
                        still.append(po)
                inv[mid]["open"] = still
            day_shifts = shifts_by_day[pid].get(day, [])
            # shortage check against today's nominal requirement
            severity = 0.0
            if day_shifts:
                need = nominal_units_shift[pid] * len(day_shifts)
                for mid in mats:
                    req = need * inv[mid]["bom"]
                    if inv[mid]["on_hand"] < 0.5 * req:
                        severity = max(severity, 1 - inv[mid]["on_hand"] / (0.5 * req))
            units_today = 0
            for s in day_shifts:
                s0, s1 = s["s0"], s["s1"]
                for lid, lmachines in by_line.items():
                    if lmachines[0]["plant_id"] != pid:
                        continue
                    ls = line_state[lid]
                    changeover = False
                    if ls["remaining"] <= 0:
                        options = [p for p in prod_by_plant[pid] if p["product_code"] != ls["product"]]
                        changeover = ls["product"] is not None
                        ls["product"] = options[int(rng.integers(0, len(options)))]["product_code"]
                        ls["remaining"] = int(rng.integers(*CAMPAIGN_SHIFTS[pid]))
                    ls["remaining"] -= 1
                    prod = next(p for p in prod_by_plant[pid] if p["product_code"] == ls["product"])
                    for m in lmachines:
                        sim = sims[m["machine_id"]]
                        ict = round(m["base_ideal_ct_sec"] * prod["ct_multiplier"], 2)
                        events = []
                        pm_min = 0.0
                        for p in sim["pms"]:
                            ov = _overlap(s0, s1, p["start"], p["end"])
                            if ov > 0:
                                pm_min += ov
                                events.append(("PL-PM", max(s0, p["start"]), ov, None))
                        ppt = SHIFT_MIN - BREAK_MIN - pm_min
                        remaining = ppt
                        for dn in sim["downs"]:
                            ov = min(_overlap(s0, s1, dn["start"], dn["end"]), remaining)
                            if ov > 0:
                                events.append((FAILURE_MODE_REASON[dn["mode"]], max(s0, dn["start"]), round(ov, 1), dn))
                                remaining -= round(ov, 1)

                        def add(code, start, dur):
                            nonlocal remaining
                            dur = round(min(dur, remaining), 1)
                            if dur >= 5:
                                events.append((code, start, dur, None))
                                remaining -= dur

                        if changeover:
                            add("UP-SU-CHG", s0 + pm_min, float(rng.uniform(*CHANGEOVER_MIN[pid])))
                        if rng.random() < 0.10:
                            add("UP-SU-ADJ", s0 + float(rng.uniform(0, 400)), float(rng.uniform(10, 30)))
                        n_jam = int(rng.poisson(1.2)) if pid == "P3" else int(rng.random() < 0.15)
                        for _ in range(n_jam):
                            add("UP-MS-JAM", s0 + float(rng.uniform(0, 460)), float(rng.uniform(5, 15)))
                        if rng.random() < 0.02:
                            add("UP-OP-ABS", s0 + float(rng.uniform(0, 300)), float(rng.uniform(30, 120)))
                        if rng.random() < 0.015:
                            add("UP-QA-HLD", s0 + float(rng.uniform(0, 300)), float(rng.uniform(30, 90)))
                        if severity > 0 and rng.random() < 0.6:
                            add("UP-MT-SHT", s0 + float(rng.uniform(0, 200)), float(rng.uniform(30, 180)) * min(1.0, 0.3 + severity))

                        unplanned = round(sum(e[2] for e in events if e[0] != "PL-PM"), 1)
                        run = round(max(ppt - unplanned, 0.0), 1)
                        dmean = float(sim["dsum"][s0 // 60: s1 // 60].mean())
                        perf = m["base_perf"] - 0.10 * dmean - (0.03 if changeover else 0) + rng.normal(0, 0.015)
                        perf = float(np.clip(perf, 0.55, 0.985))
                        total = int(run * 60 / ict * perf)
                        scrap_rate = m["base_scrap"] + 0.05 * dmean + (0.012 if changeover else 0) + abs(rng.normal(0, 0.003))
                        scrap = int(rng.binomial(total, min(scrap_rate, 0.5))) if total > 0 else 0
                        planned_qty = int((SHIFT_MIN - BREAK_MIN - pm_min) * 60 / ict * PLAN_FACTOR)
                        units_today += total
                        prod_rows.append({
                            "shift_date": d.isoformat(), "shift_code": s["shift_code"], "plant_id": pid,
                            "line_id": lid, "machine_id": m["machine_id"], "product_code": prod["product_code"],
                            "shift_minutes": SHIFT_MIN, "break_minutes": BREAK_MIN, "planned_maint_minutes": round(pm_min, 1),
                            "planned_production_minutes": round(ppt, 1), "unplanned_stop_minutes": unplanned,
                            "run_minutes": run, "ideal_cycle_time_sec": ict, "total_count": total,
                            "good_count": total - scrap, "scrap_count": scrap, "planned_qty": planned_qty,
                            "changeover_flag": int(changeover),
                        })
                        for code, start, dur, dn in events:
                            event_seq += 1
                            dt_rows.append({
                                "downtime_id": f"DT{event_seq:07d}", "machine_id": m["machine_id"], "line_id": lid,
                                "plant_id": pid, "shift_date": d.isoformat(), "shift_code": s["shift_code"],
                                "reason_code": code, "start_min": start, "duration_minutes": dur,
                                "_down_start": dn["start"] if dn else None,
                            })
            # consumption, reorder, snapshot
            for mid in mats:
                v = inv[mid]
                consumed = min(v["on_hand"], units_today * v["bom"])
                v["on_hand"] -= consumed
                on_order = sum(po["qty_ordered"] for po in v["open"])
                if day_shifts and v["on_hand"] + on_order <= v["rop"]:
                    s_id, _, lead_mean, p_on_time, max_late, p_full = sup[v["sup"]]
                    po_seq += 1
                    lead = max(2, lead_mean - int(rng.integers(0, 2)))
                    late = 0 if rng.random() < p_on_time else int(rng.integers(1, max_late + 1))
                    qty = round(v["oq"], 0)
                    rcv = qty if rng.random() < p_full else round(qty * rng.uniform(0.80, 0.97), 0)
                    po = {"po_id": f"PO{po_seq:06d}", "supplier_id": s_id, "material_id": mid, "plant_id": pid,
                          "order_day": day, "promised_day": day + lead_mean, "delivered_day": day + lead + late,
                          "qty_ordered": qty, "qty_received": rcv, "unit_cost": v["cost"]}
                    v["open"].append(po)
                    po_rows.append(po)
                    on_order += qty
                inv_rows.append({
                    "snapshot_date": d.isoformat(), "plant_id": pid, "material_id": mid,
                    "on_hand_qty": round(v["on_hand"], 1), "on_order_qty": round(on_order, 1),
                    "received_qty": round(received[mid], 1), "consumed_qty": round(consumed, 1),
                    "safety_stock_qty": round(v["safety"], 1), "reorder_point_qty": round(v["rop"], 1),
                    "unit_cost": v["cost"], "below_safety_flag": int(v["on_hand"] < v["safety"]),
                })

    # ---------------- assemble outputs
    def ts(minutes):
        return (START_TS + pd.to_timedelta(minutes, unit="min")).strftime("%Y-%m-%d %H:%M:%S")

    # work orders
    wo_rows = []
    for mid, sim in sims.items():
        m = dim_machine.set_index("machine_id").loc[mid]
        r = np.random.default_rng([seed, 500 + int(mid[1:])])
        for dn in sim["downs"]:
            dur = dn["end"] - dn["start"]
            lo, hi = PARTS_COST[dn["mode"]]
            wo_rows.append({"machine_id": mid, "plant_id": m["plant_id"], "wo_type": "CORRECTIVE", "priority": "P1",
                            "failure_mode": dn["mode"], "reason_code": FAILURE_MODE_REASON[dn["mode"]],
                            "sort_key": dn["start"], "reported_ts": ts(dn["start"]),
                            "work_start_ts": ts(dn["start"] + dn["response"]), "completed_ts": ts(dn["end"]),
                            "downtime_minutes": dur, "labor_hours": round((dur - dn["response"]) / 60 * r.choice([1, 2]), 2),
                            "parts_cost": round(float(r.uniform(lo, hi)), 2), "finding": "FAILURE_REPAIRED", "status": "COMPLETED"})
        for p in sim["pms"]:
            dur = p["end"] - p["start"]
            wo_rows.append({"machine_id": mid, "plant_id": m["plant_id"], "wo_type": "PREVENTIVE", "priority": "P3",
                            "failure_mode": p.get("mode", ""), "reason_code": "PL-PM", "sort_key": p["start"],
                            "reported_ts": ts(p["start"] - 7 * 1440), "work_start_ts": ts(p["start"]),
                            "completed_ts": ts(p["end"]), "downtime_minutes": dur,
                            "labor_hours": round(dur / 60 * 2, 2), "parts_cost": round(float(r.uniform(80, 600)), 2),
                            "finding": p["finding"], "status": "COMPLETED"})
    wo = pd.DataFrame(wo_rows).sort_values(["sort_key", "machine_id"]).reset_index(drop=True)
    wo.insert(0, "wo_id", [f"WO{i + 1:06d}" for i in range(len(wo))])
    wo_key = {(r.machine_id, r.sort_key): r.wo_id for r in wo.itertuples() if r.wo_type == "CORRECTIVE"}

    dt = pd.DataFrame(dt_rows)
    if len(dt):
        dt["start_ts"] = dt["start_min"].map(ts)
        dt["end_ts"] = (dt["start_min"] + dt["duration_minutes"]).map(ts)
        dt["wo_id"] = [wo_key.get((m, s)) if s is not None and not pd.isna(s) else None
                       for m, s in zip(dt["machine_id"], dt["_down_start"])]
        dt["event_id"] = np.where(dt["wo_id"].notna(), "EV-" + dt["wo_id"].fillna(""), "EV-" + dt["downtime_id"])
        dt["segment_no"] = dt.groupby("event_id").cumcount() + 1
        dt = dt[["downtime_id", "event_id", "segment_no", "machine_id", "line_id", "plant_id", "shift_date",
                 "shift_code", "reason_code", "start_ts", "end_ts", "duration_minutes", "wo_id"]]
    wo = wo.drop(columns=["sort_key"])

    po = pd.DataFrame(po_rows)
    if len(po):
        to_date = lambda x: (START_DATE + timedelta(days=int(x))).isoformat()
        po["order_date"] = po["order_day"].map(to_date)
        po["promised_date"] = po["promised_day"].map(to_date)
        po["delivered_date"] = [to_date(x) if x < days else None for x in po["delivered_day"]]
        po["status"] = np.where(po["delivered_day"] < days, "RECEIVED", "OPEN")
        po["on_time_flag"] = np.where(po["status"] == "RECEIVED", (po["delivered_day"] <= po["promised_day"]).astype(int), None)
        po["in_full_flag"] = np.where(po["status"] == "RECEIVED", (po["qty_received"] >= po["qty_ordered"]).astype(int), None)
        po.loc[po["status"] == "OPEN", "qty_received"] = None
        po = po[["po_id", "supplier_id", "material_id", "plant_id", "order_date", "promised_date", "delivered_date",
                 "qty_ordered", "qty_received", "unit_cost", "status", "on_time_flag", "in_full_flag"]]

    dim_plant = pd.DataFrame(PLANTS)
    dim_shift = pd.DataFrame([{"shift_code": c, "shift_name": f"Shift {c}", "start_time": f"{h:02d}:00",
                               "end_time": f"{(h + 8) % 24:02d}:00", "crosses_midnight": int(h + 8 > 24)}
                              for c, h in SHIFT_START_HOUR.items()])
    dim_reason = pd.DataFrame(REASON_CODES, columns=["reason_code", "level1_planned_unplanned", "level2_category",
                                                     "level3_reason", "oee_treatment", "six_big_loss",
                                                     "traditional_loss", "is_equipment_failure"])
    dim_reason["is_equipment_failure"] = dim_reason["is_equipment_failure"].astype(int)
    dim_material = pd.DataFrame([{"material_id": m[0], "plant_id": m[1], "material_desc": m[2], "uom": m[3],
                                  "supplier_id": m[4], "qty_per_unit": m[5], "unit_cost": m[6], "safety_days": m[7]}
                                 for m in MATERIALS])
    dim_supplier = pd.DataFrame([{"supplier_id": s[0], "supplier_name": s[1], "contract_lead_time_days": s[2]}
                                 for s in SUPPLIERS])
    dim_machine_out = dim_machine[["machine_id", "line_id", "plant_id", "machine_name", "machine_type", "criticality",
                                   "install_year", "base_ideal_ct_sec"]]

    files = {
        "dim_plant.csv": dim_plant, "dim_line.csv": dim_line, "dim_machine.csv": dim_machine_out,
        "dim_product.csv": dim_product, "dim_shift.csv": dim_shift, "dim_reason_code.csv": dim_reason,
        "dim_material.csv": dim_material, "dim_supplier.csv": dim_supplier,
        "fact_production_shift.csv": pd.DataFrame(prod_rows), "fact_downtime_event.csv": dt,
        "fact_maintenance_work_order.csv": wo, "fact_inventory_snapshot.csv": pd.DataFrame(inv_rows),
        "fact_supplier_delivery.csv": po,
    }
    manifest = {"seed": seed, "days": days, "start_date": START_DATE.isoformat(), "row_counts": {}}
    for name, df in files.items():
        df.to_csv(out_dir / name, index=False, lineterminator="\n")
        manifest["row_counts"][name] = int(len(df))

    if write_sensor:
        sensor_all = 0
        for pid in SHIFT_PATTERN:
            frames = [sims[m["machine_id"]]["sensor_df"] for m in machines if m["plant_id"] == pid]
            sdf = pd.concat(frames, ignore_index=True)
            pdir = out_dir / "sensor_hourly" / f"plant={pid}"
            pdir.mkdir(parents=True, exist_ok=True)
            sdf.to_parquet(pdir / "part-0.parquet", index=False, compression="zstd")
            sensor_all += len(sdf)
        week = pd.concat([sims[m["machine_id"]]["sensor_df"].iloc[24 * 7: 24 * 14] for m in machines], ignore_index=True)
        week.to_csv(out_dir / "sensor_hourly_sample_week.csv", index=False, lineterminator="\n")
        manifest["row_counts"]["sensor_hourly (parquet, all plants)"] = int(sensor_all)
        manifest["row_counts"]["sensor_hourly_sample_week.csv"] = int(len(week))

    manifest["failures_simulated"] = int(sum(len(s["downs"]) for s in sims.values()))
    manifest["failures_averted_by_pm"] = int(sum(sum(p["finding"] == "DEFECT_CORRECTED" for p in s["pms"]) for s in sims.values()))
    (out_dir / "generation_manifest.json").write_text(json.dumps(manifest, indent=2))
    return manifest


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--days", type=int, default=365)
    ap.add_argument("--seed", type=int, default=SEED)
    args = ap.parse_args()
    manifest = generate(Path(args.out), args.days, args.seed)
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
