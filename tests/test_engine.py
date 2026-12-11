"""Engine tests: two projects from one install, study lifecycle, orphans, type lookup chain."""
import pytest

from simflow import Study, all_studies, clean, run_study
from simflow.project import list_study_types, registered_projects, settings
from simflow.scaffold import init_project, new_study


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMFLOW_HOME", str(tmp_path / "home"))
    settings.cache_clear()


def make(tmp_path, monkeypatch, name, prefix):
    root = init_project(tmp_path / name / "sim", name, prefix)
    monkeypatch.chdir(root)
    return root


def test_two_projects_one_install(tmp_path, monkeypatch):
    a = make(tmp_path, monkeypatch, "ProjA", "A-S")
    sa = Study(new_study(a, "eigenmode_sweep", "first"))
    assert sa.name.startswith("A-S001_")
    assert set(run_study(sa)["status"]) == {"done"}

    b = make(tmp_path, monkeypatch, "ProjB", "B-S")
    sb = Study(new_study(b, "mesh_convergence", "conv"))
    assert set(run_study(sb)["status"]) == {"done"}
    assert Study.open("S001").path == sb.path          # prefix completion inside project B

    assert set(registered_projects()) == {"ProjA", "ProjB"}
    df = all_studies()
    assert sorted(df["project"].to_list()) == ["ProjA", "ProjB"]


def test_resume_extend_orphans(tmp_path, monkeypatch):
    root = make(tmp_path, monkeypatch, "P", "S")
    st = Study(new_study(root, "eigenmode_sweep", "x"))
    first = run_study(st)
    again = run_study(st)
    assert again["finished"].to_list() == first["finished"].to_list()   # nothing re-ran

    y = st.path / "study.yaml"
    y.write_text(y.read_text().replace("[2000, 3000, 4000]", "[2000, 3000, 4000, 5000]"))
    df = run_study(st)
    assert len(df) == 4 and df["id"].to_list()[-1] == "r004"

    y.write_text(y.read_text().replace("overrides: {}", "overrides: {geometry.gap: 9.0}", 1))
    df = run_study(st)
    assert df.filter(~df["current"]).height == 4                     # old ones orphaned
    moved = clean(st, include_done=True)
    assert len(moved) == 4 and (st.path / "_trash").exists()


def test_type_lookup_chain(tmp_path, monkeypatch):
    root = make(tmp_path, monkeypatch, "P", "S")
    assert dict(list_study_types(root))["eigenmode_sweep"] == "built-in"
    import shutil
    from simflow.project import PKG_DATA
    shutil.copytree(PKG_DATA / "study_types/eigenmode_sweep", root / "templates/study_types/eigenmode_sweep")
    assert dict(list_study_types(root))["eigenmode_sweep"] == "project"


def test_project_code_isolation(tmp_path, monkeypatch):
    """Each project's own `pipelines` package is used, even in one Python session."""
    a = make(tmp_path, monkeypatch, "ProjA", "A-S")
    (a / "pipelines" / "marker.py").write_text("WHO = 'A'\n")
    b = make(tmp_path, monkeypatch, "ProjB", "B-S")
    (b / "pipelines" / "marker.py").write_text("WHO = 'B'\n")
    from simflow.study import load_pipeline
    import importlib
    from simflow.project import activate
    activate(a); assert importlib.import_module("pipelines.marker").WHO == "A"
    activate(b); assert importlib.import_module("pipelines.marker").WHO == "B"
    activate(a); assert importlib.import_module("pipelines.marker").WHO == "A"
