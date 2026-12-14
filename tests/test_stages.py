"""Stage-level engine behaviour: fingerprints, _root, purging edited project code,
kept failure folders."""
import json
import logging

import pytest
from omegaconf import OmegaConf

from simflow import Study, prototype, run_study
from simflow.project import settings
from simflow.scaffold import init_project, new_study

PIPELINE = '''
import hashlib
import logging
import warnings
from pathlib import Path

from simflow import Pipeline, Stage
from components import shape          # project code outside pipelines/


def fingerprint(cfg):
    return hashlib.sha256((Path(cfg._root) / "components" / "shape.py").read_bytes()).hexdigest()


def geometry(cfg, inputs, out):
    (out / "root.txt").write_text(cfg._root)
    return {"k": shape.K}


def solve(cfg, inputs, out):
    print("solving")
    logging.getLogger("physics.lib").info("mesh has %d cells", 42)
    logging.getLogger("physics.lib").debug("too detailed")
    warnings.warn("coarse mesh")
    if cfg.get("fail"):
        (out / "partial.log").write_text("solver output before the crash")
        raise RuntimeError("boom")
    return {"ok": 1}


PIPE = Pipeline([
    Stage("geometry", geometry, "geometry", fingerprint="pipelines.fpdemo:fingerprint"),
    Stage("solve", solve, "solver", upstream=["geometry"]),
])
'''

STUDY = '''
pipeline: pipelines.fpdemo:PIPE
base:
  geometry: templates/configs/toy/geometry.yaml
  solver: templates/configs/toy/solver.yaml
overrides: {}
groups:
  - label: A_x
    sweep: {mode: grid, params: {geometry.length: [1, 2]}}
'''


@pytest.fixture
def study(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMFLOW_HOME", str(tmp_path / "home"))
    settings.cache_clear()
    root = init_project(tmp_path / "P" / "sim", "P", "S")
    monkeypatch.chdir(root)
    (root / "components" / "shape.py").write_text("K = 1\n")
    (root / "pipelines" / "fpdemo.py").write_text(PIPELINE)
    st = Study(new_study(root, "toy_sweep", "fp"))
    (st.path / "study.yaml").write_text(STUDY)
    return st


def meta(run_dir):
    return json.loads((run_dir / "meta.json").read_text())


def test_fingerprint_root_and_purge(study):
    df = run_study(study)
    assert set(df["status"]) == {"done"} and set(df["res.k"]) == {1}
    rd = study.run_dirs()[0]
    m = meta(rd)
    assert m["format"] == 2
    assert len(m["stages"]["geometry"]["fingerprint"]) == 64
    assert "fingerprint" not in m["stages"]["solve"]            # none registered
    # _root reaches the stage, but is never written to config.yaml
    assert (rd / "geometry" / "root.txt").read_text() == str(study.root)
    assert "_root" not in OmegaConf.to_container(OmegaConf.load(rd / "config.yaml"))["geometry"]
    # the second point reuses nothing (different length), but a rerun reuses everything
    again = run_study(study)
    assert again["finished"].to_list() == df["finished"].to_list()
    key0 = m["stages"]["geometry"]["key"]

    # editing project code: new fingerprint -> new key -> geometry and solve rerun,
    # and the edited module is really used (purged from sys.modules, not served stale)
    (study.root / "components" / "shape.py").write_text("K = 22\n")
    df2 = run_study(study)
    assert set(df2["res.k"]) == {22}
    m2 = meta(rd)
    assert m2["stages"]["geometry"]["key"] != key0
    assert m2["stages"]["solve"]["key"] != m["stages"]["solve"]["key"]


def test_failed_stage_keeps_partial_outputs(study):
    rd = prototype(study, "p", overrides={"solver.fail": True})
    m = meta(rd)
    assert m["status"] == "failed" and m["failed_stage"] == "solve"
    assert m["failed_dir"] == ".solve.failed"
    assert (rd / ".solve.failed" / "partial.log").read_text().startswith("solver output")
    assert ".solve.failed/" in (rd / "error.txt").read_text()
    assert not (rd / ".solve.tmp").exists() and not (rd / "solve").exists()

    rd = prototype(study, "p")                       # fixed: the failure folder goes away
    m = meta(rd)
    assert m["status"] == "done" and "failed_dir" not in m
    assert not (rd / ".solve.failed").exists() and (rd / "solve" / "STAGE.json").exists()
    assert m["stages"]["geometry"]["status"] == "done"   # computed by the first call, reused


def test_fingerprint_error_fails_the_run(study):
    (study.root / "components" / "shape.py").unlink()     # fingerprint can't read its file
    (study.root / "components" / "shape.py").with_name("shape2.py").write_text("K = 3\n")
    (study.root / "pipelines" / "fpdemo.py").write_text(
        PIPELINE.replace("from components import shape", "from components import shape2 as shape"))
    df = run_study(study)
    assert set(df["status"]) == {"failed"} and set(df["failed_stage"]) == {"geometry"}
    rd = study.run_dirs()[0]
    assert "FileNotFoundError" in (rd / "error.txt").read_text()
    assert not any(p.name.startswith(".geometry") for p in rd.iterdir())


def test_stage_log_collects_prints_logging_and_warnings(study, capsys):
    rd = prototype(study, "log")
    log = (rd / "solve" / "stage.log").read_text()
    assert "solving" in log and "physics.lib: mesh has 42 cells" in log and "coarse mesh" in log
    assert "too detailed" not in log                      # INFO and up only
    assert not (rd / "geometry" / "stage.log").exists()   # silent stage: no empty log file
    assert "solving" in capsys.readouterr().out           # still shown, e.g. in a notebook
    assert logging.getLogger().level == logging.WARNING   # global logging restored
    assert not list(rd.glob(".*.log"))

    rd = prototype(study, "log", overrides={"solver.fail": True})
    assert "solving" in (rd / ".solve.failed" / "stage.log").read_text()
