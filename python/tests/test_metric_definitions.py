"""Metric-drift guard: every governed metric is implemented in DAX and in a gold view (Tableau source)."""
import re

import yaml

from conftest import REPO_ROOT

DAX = (REPO_ROOT / "powerbi" / "measures.dax").read_text()


def _load():
    return yaml.safe_load((REPO_ROOT / "metrics" / "metric_definitions.yml").read_text())["metrics"]


def dax_measures(text: str = DAX) -> dict[str, str]:
    """name -> body. A measure starts at column 0 with 'Name =' (names never contain '[')."""
    starts = [m for m in re.finditer(r"(?m)^([^\s/][^=\n]*?) =(?: |$)", text) if "[" not in m.group(1)]
    out = {}
    for i, m in enumerate(starts):
        end = starts[i + 1].start() if i + 1 < len(starts) else len(text)
        out[m.group(1).strip()] = text[m.end():end]
    return out


def test_parser_finds_expected_measures():
    names = dax_measures()
    assert len(names) >= 40
    assert "OEE %" in names and "MTBF (h)" in names


def test_every_metric_has_dax_measure():
    names = dax_measures()
    missing = [m["dax_measure"] for m in _load() if m["dax_measure"] not in names]
    assert not missing, missing


def test_every_metric_has_gold_view_in_duckdb_and_fabric():
    duck = (REPO_ROOT / "sql" / "03_gold_views.sql").read_text()
    tsql = (REPO_ROOT / "fabric" / "warehouse" / "gold_views.sql").read_text()
    for m in _load():
        assert f"VIEW {m['gold_view']}" in duck, m["gold_view"]
        assert f"gold.{m['gold_view']}" in tsql, m["gold_view"]


def test_only_flagged_antipattern_averages_oee_rows():
    offenders = [n for n, body in dax_measures().items()
                 if "AVERAGEX" in body and "fully_productive" in body and "WRONG" not in n]
    assert not offenders, offenders
    assert any("WRONG" in n for n in dax_measures())
