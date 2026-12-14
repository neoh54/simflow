"""simflow + ZeroHeliumKit end to end, on the project skeleton's example design.

Skipped when ZHK or FreeFem++ is missing. Each design -> mesh -> FreeFEM chain takes a
few seconds.
"""
import json

import pytest

zhk = pytest.importorskip("zeroheliumkit")
from zeroheliumkit.freefem.runner import detect_freefem  # noqa: E402

from simflow import Study, prototype, run_study  # noqa: E402
from simflow.project import settings  # noqa: E402
from simflow.scaffold import init_project, new_study  # noqa: E402

if detect_freefem() is None:
    pytest.skip("FreeFem++ not installed", allow_module_level=True)


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMFLOW_HOME", str(tmp_path / "home"))
    settings.cache_clear()
    root = init_project(tmp_path / "P" / "sim", "P", "S")
    monkeypatch.chdir(tmp_path)          # anywhere but the project: paths come from _root
    return root


def statuses(rd):
    stages = json.loads((rd / "meta.json").read_text())["stages"]
    return {name: s["status"] for name, s in stages.items()}


def test_sweep_component_edit_and_solver_change(root):
    st = Study(new_study(root, "capacitance_sweep", "radius"))
    y = st.path / "study.yaml"
    y.write_text(y.read_text().replace("[1.5, 2.0, 2.5]", "[1.5, 2.5]"))
    df = run_study(st)
    assert set(df["status"]) == {"done"} and len(df) == 2
    assert {"res.C_trap_gnd", "res.C_gnd_trap", "res.n_elements"} <= set(df.columns)
    # a bigger trap couples more strongly to ground
    c = dict(zip(df["design.params.radius"], df["res.C_trap_gnd"]))
    assert c[2.5] > c[1.5]
    rd = st.run_dirs()[0]
    design_yaml = (rd / "design" / "design.yaml").read_text()
    assert "root:components/electrodes.py" in design_yaml     # the fingerprint followed it
    assert str(root) not in (rd / "config.yaml").read_text()   # _root never stored
    log = (rd / "mesh" / "stage.log").read_text()               # ZHK's logger, captured
    assert "mesh saved" in log and ".mesh.tmp" not in log and str(rd / "mesh") in log

    # unchanged: nothing reruns
    again = run_study(st)
    assert again["finished"].to_list() == df["finished"].to_list()

    # editing a component the design imports reruns the whole chain
    comp = root / "components" / "electrodes.py"
    comp.write_text(comp.read_text() + "\n# a comment changes the file\n")
    run_study(st)
    assert set(statuses(rd).values()) == {"done"}            # all recomputed, none linked

    # a solver change reruns only FreeFEM: design and mesh come from the same run folder
    y.write_text(y.read_text().replace("overrides: {}                           # applied",
                                       "overrides: {freefem.dielectric_constants.DIELECTRIC: 9.0}  # applied"))
    df = run_study(st)
    cur = df.filter(df["current"])
    assert set(cur["status"]) == {"done"} and len(cur) == 2 and len(df) == 4   # 2 orphans
    new = [d for d in st.run_dirs() if d.name.startswith(("r003", "r004"))]
    assert len(new) == 2
    for d in new:
        s = statuses(d)
        assert s["design"] == s["mesh"] == "linked"
        assert s["freefem_solve"] == s["freefem_results"] == "done"


def test_failed_solver_keeps_logs(root):
    st = Study(new_study(root, "capacitance_sweep", "fail"))
    # a "FreeFem++" that exits with an error: ZHK raises, its logs stay in the failed folder
    rd = prototype(st, "bad", overrides={"freefem._executable": "/usr/bin/false", "freefem._retry": 0})
    meta = json.loads((rd / "meta.json").read_text())
    assert meta["status"] == "failed" and meta["failed_stage"] == "freefem_solve", meta.get("error")
    failed = rd / ".freefem_solve.failed"
    assert failed.is_dir() and meta["failed_dir"] == failed.name
    assert (failed / "logs" / "ff_trap.log").exists()            # the solver's own logs
    assert ".freefem_solve.failed/logs/" in meta["error"]        # the error points at them
    assert ".tmp" not in (rd / "error.txt").read_text()
    assert (rd / "mesh" / "STAGE.json").exists()               # upstream stages kept


def test_mesh_convergence_labels_and_columns(root):
    st = Study(new_study(root, "mesh_convergence", "conv"))
    labels = sorted(p.label for p in st.points())
    assert labels == ["sf0.5_p1", "sf0.5_p2", "sf1_p1", "sf1_p2", "sf2_p1", "sf2_p2"]
    y = st.path / "study.yaml"
    y.write_text(y.read_text().replace("[2.0, 1.0, 0.5]", "[2.0, 1.0]").replace("[1, 2]", "[1]"))
    df = run_study(st)
    assert set(df["status"]) == {"done"}
    n = dict(zip(df["mesh.gmsh.size_factor"], df["res.n_elements"]))
    assert n[1.0] > 1.3 * n[2.0]                  # size_factor refines the whole mesh


def test_list_entry_sweep_gets_a_column(root):
    st = Study(new_study(root, "capacitance_sweep", "vin"))
    y = st.path / "study.yaml"
    y.write_text(y.read_text().replace("design.params.radius: [1.5, 2.0, 2.5]",
                                       "mesh.gmsh.fields.Box.0.VIn: [2.0]"))
    df = run_study(st)
    assert set(df["status"]) == {"done"}
    assert df["mesh.gmsh.fields.Box.0.VIn"].to_list() == [2.0]  # swept list entry as a column


def test_released_placement_is_simulated_from_frozen_source(root, monkeypatch):
    """A study on `ref: T001-A/t1` (a released placement) builds from the release's frozen
    source; editing the live components reruns live references only."""
    import os
    import shutil
    import subprocess
    if shutil.which("git") is None:
        pytest.skip("git not installed")
    from simflow.release import release
    from simflow.tapeout import new_tapeout
    for k, v in {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
                 "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
                 "GIT_CONFIG_GLOBAL": os.devnull}.items():
        monkeypatch.setenv(k, v)
    t = new_tapeout(root, "run 1")                  # T001-A/t1 = D001:default
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "init"]):
        subprocess.run(["git", *args], cwd=root.parent, check=True, capture_output=True)
    release(t, lock=False)

    st = Study(new_study(root, "capacitance_sweep", "released"))
    live = prototype(st, "live", overrides={"design.ref": "D001"})
    fab = prototype(st, "fab", overrides={"design.ref": "T001-A/t1"})
    c_live = json.loads((live / "freefem_results" / "summary.json").read_text())
    c_fab = json.loads((fab / "freefem_results" / "summary.json").read_text())
    assert c_fab["C_trap_gnd"] == pytest.approx(c_live["C_trap_gnd"])   # same code, same result
    design_yaml = (fab / "design" / "design.yaml").read_text()
    assert "release/source" in design_yaml                                # built from the release

    stamp = {rd: (rd / "design" / "STAGE.json").read_text() for rd in (live, fab)}
    comp = root / "components" / "electrodes.py"
    comp.write_text(comp.read_text().replace("Circle(radius)", "Circle(radius * 1.2)"))
    prototype(st, "live", overrides={"design.ref": "D001"})
    prototype(st, "fab", overrides={"design.ref": "T001-A/t1"})
    assert (live / "design" / "STAGE.json").read_text() != stamp[live]    # rebuilt
    assert (fab / "design" / "STAGE.json").read_text() == stamp[fab]      # untouched
    c_live2 = json.loads((live / "freefem_results" / "summary.json").read_text())
    assert c_live2["C_trap_gnd"] > c_live["C_trap_gnd"]                   # bigger trap
