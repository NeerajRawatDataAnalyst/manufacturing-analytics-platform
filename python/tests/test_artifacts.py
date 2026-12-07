"""Static checks on cloud artefacts that cannot run locally: notebook format, JSON validity, Mermaid presence."""
import ast
import json
import re

import pytest

from conftest import REPO_ROOT

NOTEBOOKS = sorted((REPO_ROOT / "databricks").glob("*.py"))
JSON_FILES = sorted(list((REPO_ROOT / "databricks").rglob("*.json")) + list((REPO_ROOT / "fabric").rglob("*.json"))
                    + list((REPO_ROOT / "adf").rglob("*.json")))


@pytest.mark.parametrize("nb", NOTEBOOKS, ids=lambda p: p.name)
def test_databricks_notebook_source_format(nb):
    text = nb.read_text(encoding="utf-8")
    assert text.startswith("# Databricks notebook source\n")
    assert text.count("# COMMAND ----------") >= 2
    ast.parse(text)  # valid Python (MAGIC lines are comments)


def test_expected_notebooks_present():
    names = {p.stem for p in NOTEBOOKS}
    assert {"01_bronze_ingest", "02_silver_conform", "03_gold_star_schema", "04_feature_engineering",
            "05_train_register_mlflow", "06_batch_scoring"} <= names


@pytest.mark.parametrize("path", JSON_FILES, ids=lambda p: p.name)
def test_json_artifacts_parse(path):
    json.loads(path.read_text(encoding="utf-8"))


def test_job_json_jobs_api_21_shape():
    job = json.loads((REPO_ROOT / "databricks" / "workflows" / "job.json").read_text())
    keys = {t["task_key"] for t in job["tasks"]}
    for t in job["tasks"]:
        for dep in t.get("depends_on", []):
            assert dep["task_key"] in keys, dep
        assert ("notebook_task" in t) or ("condition_task" in t)
        if "notebook_task" in t:
            nb = t["notebook_task"]["notebook_path"].rsplit("/", 1)[-1]
            assert (REPO_ROOT / "databricks" / f"{nb}.py").exists(), nb
            assert t["job_cluster_key"] in {c["job_cluster_key"] for c in job["job_clusters"]}


def test_architecture_has_six_mermaid_views():
    text = (REPO_ROOT / "architecture" / "README.md").read_text(encoding="utf-8")
    assert text.count("```mermaid") >= 6
    for view in ["Business", "Solution", "Data", "ETL", "Analytics", "Security"]:
        assert re.search(rf"(?m)^## \d\. {view}", text), view
    assert "click " not in text and "<br" not in text


def test_no_secrets_in_repo():
    pattern = re.compile(r"(?i)(AccountKey=|SharedAccessSignature=|sv=20\d\d-|dapi[0-9a-f]{32}|-----BEGIN [A-Z ]*PRIVATE KEY)")
    for p in REPO_ROOT.rglob("*"):
        if p.is_file() and ".venv" not in p.parts and p.name != "test_artifacts.py" and p.suffix in {".py", ".json", ".sql", ".kql", ".md", ".yml", ".dax"}:
            assert not pattern.search(p.read_text(encoding="utf-8", errors="ignore")), p
