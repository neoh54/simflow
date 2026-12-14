"""Regression tests for this project's pipelines: small known cases end to end.

Replace the expectations with a coarse real case of yours and a known value (e.g. from a
converged study), with a tolerance. Run from the project:  pytest -q tests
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


def test_toy_end_to_end(project):
    study = Study(new_study(project, "toy_sweep", "regression"))
    df = run_study(study)
    assert set(df["status"]) == {"done"}
    row = df.filter(df["geometry.length"] == 3000).row(0, named=True)
    expected = 3e5 / (2 * 3000 * math.sqrt(11.45))      # the toy model's own formula
    assert row["res.f0_GHz"] == pytest.approx(expected, rel=1e-3)


def test_capacitance_end_to_end(project):
    pytest.importorskip("zeroheliumkit")
    from zeroheliumkit.freefem.runner import detect_freefem
    if detect_freefem() is None:
        pytest.skip("FreeFem++ not installed")
    study = Study(new_study(project, "capacitance_sweep", "regression"))
    y = study.path / "study.yaml"
    y.write_text(y.read_text().replace("[1.5, 2.0, 2.5]", "[2.0]"))   # one point is enough
    df = run_study(study)
    assert set(df["status"]) == {"done"}
    row = df.row(0, named=True)
    assert row["res.n_electrodes"] == 2
    # trap-ground mutual capacitance of the example design on the default mesh, in eps0*um;
    # loose: it's a coarse mesh (the two estimates C_trap_gnd / C_gnd_trap differ by ~8%)
    assert row["res.C_trap_gnd"] == pytest.approx(122.6, rel=0.05)
    assert row["res.C_gnd_trap"] == pytest.approx(113.8, rel=0.05)
