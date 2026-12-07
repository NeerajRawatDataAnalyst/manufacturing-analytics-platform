"""
Optional module - natural-language shift summaries (DESIGN + local deterministic fallback; no LLM API call).

Pattern: "facts first, words second".
1. build_shift_facts()   -> a small JSON fact pack computed from GOLD tables (the only numbers the LLM may use)
2. build_prompt()        -> system + user prompt that constrains the model to the fact pack
3. template_summary()    -> deterministic summary used as fallback and as the evaluation reference
4. numbers_grounded()    -> guardrail: every number in a generated summary must exist in the fact pack

In the target architecture step 2 is sent to an LLM endpoint selected under docs/llmops.md
(e.g. Azure OpenAI / Azure AI Foundry with private networking); the response is rejected and the
template used instead if numbers_grounded() fails. This repo ships no API client on purpose.

Usage:
    python python/shift_summary.py --plant P1 --date 2025-10-14 --shift A
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import pandas as pd

import oee

REPO_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = REPO_ROOT / "sample-data"

SYSTEM_PROMPT = (
    "You are a manufacturing shift-handover assistant. Write a concise summary (max 120 words) for the "
    "incoming shift supervisor. Use ONLY numbers present in the JSON fact pack; do not compute new numbers, "
    "do not speculate about root causes that are not in the facts, and say 'not available' if asked for data "
    "that is missing. Order: OEE vs target, biggest loss, equipment risk, actions."
)


def build_shift_facts(data_dir: Path, plant_id: str, shift_date: str, shift_code: str,
                      oee_target: float = 0.80) -> dict:
    prod = pd.read_csv(data_dir / "fact_production_shift.csv")
    dt = pd.read_csv(data_dir / "fact_downtime_event.csv")
    reasons = pd.read_csv(data_dir / "dim_reason_code.csv")
    sel = (prod["plant_id"] == plant_id) & (prod["shift_date"] == shift_date) & (prod["shift_code"] == shift_code)
    p = prod[sel]
    if p.empty:
        raise ValueError("no production for that plant/date/shift")
    g = oee.aggregate_oee(p).iloc[0]
    d = dt[(dt["plant_id"] == plant_id) & (dt["shift_date"] == shift_date) & (dt["shift_code"] == shift_code)]
    d = d.merge(reasons, on="reason_code")
    d = d[d["oee_treatment"] == "AVAILABILITY"]
    top = d.groupby("level3_reason")["duration_minutes"].sum().sort_values(ascending=False)
    worst = oee.aggregate_oee(p, ["line_id"])["oee"].sort_values()
    return {
        "plant_id": plant_id, "shift_date": shift_date, "shift_code": shift_code,
        "oee_pct": round(100 * g["oee"], 1), "oee_target_pct": round(100 * oee_target, 1),
        "availability_pct": round(100 * g["availability"], 1), "performance_pct": round(100 * g["performance"], 1),
        "quality_pct": round(100 * g["quality"], 1), "good_units": int(g["good_count"]),
        "scrap_units": int(g["total_count"] - g["good_count"]),
        "top_loss_reason": top.index[0] if len(top) else None,
        "top_loss_minutes": round(float(top.iloc[0]), 1) if len(top) else 0.0,
        "worst_line": worst.index[0], "worst_line_oee_pct": round(100 * float(worst.iloc[0]), 1),
        "equipment_failures": int(d["is_equipment_failure"].sum()),
    }


def build_prompt(facts: dict) -> list[dict]:
    return [{"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": "Fact pack:\n" + json.dumps(facts, indent=2)}]


def template_summary(f: dict) -> str:
    gap = "above" if f["oee_pct"] >= f["oee_target_pct"] else "below"
    s = (f"Plant {f['plant_id']} shift {f['shift_code']} on {f['shift_date']}: OEE {f['oee_pct']}% "
         f"({gap} the {f['oee_target_pct']}% target; A {f['availability_pct']}% / P {f['performance_pct']}% / "
         f"Q {f['quality_pct']}%). Good units {f['good_units']}, scrap {f['scrap_units']}. ")
    if f["top_loss_reason"]:
        s += f"Largest availability loss: {f['top_loss_reason']} ({f['top_loss_minutes']} min). "
    s += f"Weakest line: {f['worst_line']} at {f['worst_line_oee_pct']}% OEE. "
    s += f"Equipment failure segments this shift: {f['equipment_failures']}."
    return s


def numbers_grounded(text: str, facts: dict) -> bool:
    """Every number in the text must appear in the fact pack (as value or as part of the date)."""
    allowed = set()
    for v in facts.values():
        if isinstance(v, (int, float)):
            allowed |= {str(v), f"{v:g}", str(int(v)) if float(v).is_integer() else str(v)}
        elif isinstance(v, str):
            allowed |= set(re.findall(r"\d+(?:\.\d+)?", v))
    found = re.findall(r"\d+(?:\.\d+)?", text)
    return all(n in allowed for n in found)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--plant", default="P1")
    ap.add_argument("--date", default="2025-10-14")
    ap.add_argument("--shift", default="A")
    a = ap.parse_args()
    facts = build_shift_facts(DATA_DIR, a.plant, a.date, a.shift)
    summary = template_summary(facts)
    print(json.dumps({"facts": facts, "prompt": build_prompt(facts), "template_summary": summary,
                      "grounded": numbers_grounded(summary, facts)}, indent=2))


if __name__ == "__main__":
    main()
