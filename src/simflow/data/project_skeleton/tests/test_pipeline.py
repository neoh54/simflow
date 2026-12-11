"""Regression test for this project's pipeline: a tiny known case end to end.

Replace the toy expectation with a coarse real geometry and a known value
(e.g. from a converged study), with a tolerance.  Run from the project:  pytest -q tests
"""
import math
import shutil
from pathlib import Path

import pytest

from simflow import Study, run_study
from simflow.project import settings
from simflow.scaffold import new_study

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def project(tmp_path, monkeypatch):
    dst = tmp_path / "proj"
    shutil.copytree(ROOT, dst, ignore=shutil.ignore_patterns("studies", ".git", "__pycache__"))
    (dst / "studies").mkdir()
    monkeypatch.chdir(dst)
    monkeypatch.setenv("SIMFLOW_HOME", str(tmp_path / "home"))
    settings.cache_clear()
    return dst


def test_eigenmode_end_to_end(project):
    study = Study(new_study(project, "eigenmode_sweep", "regression"))
    df = run_study(study)
    assert set(df["status"]) == {"done"}
    row = df.filter(df["geometry.length"] == 3000).row(0, named=True)
    expected = 3e5 / (2 * 3000 * math.sqrt(11.45))      # toy model; replace with a real value
    assert row["res.f0_GHz"] == pytest.approx(expected, rel=1e-3)
