import sys
from pathlib import Path

import pytest

PY_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = PY_DIR.parent
sys.path.insert(0, str(PY_DIR))


@pytest.fixture(scope="session")
def small_dataset(tmp_path_factory):
    """28 days of synthetic data, generated once per test session (deterministic)."""
    from generate_data import generate

    out = tmp_path_factory.mktemp("sample28")
    generate(out, days=28, seed=42)
    return out


@pytest.fixture(scope="session")
def full_dataset():
    d = REPO_ROOT / "sample-data"
    if not (d / "fact_production_shift.csv").exists():
        pytest.skip("sample-data not generated - run python python/generate_data.py")
    return d
