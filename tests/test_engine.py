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
    sa = Study(new_study(a, "toy_sweep", "first"))
    assert sa.name.startswith("A-S001_")
    assert set(run_study(sa)["status"]) == {"done"}

    b = make(tmp_path, monkeypatch, "ProjB", "B-S")
    sb = Study(new_study(b, "toy_sweep", "conv"))
    assert set(run_study(sb)["status"]) == {"done"}
    assert Study.open("S001").path == sb.path          # prefix completion inside project B

    assert set(registered_projects()) == {"ProjA", "ProjB"}
    df = all_studies()
    assert sorted(df["project"].to_list()) == ["ProjA", "ProjB"]


def test_resume_extend_orphans(tmp_path, monkeypatch):
    root = make(tmp_path, monkeypatch, "P", "S")
    st = Study(new_study(root, "toy_sweep", "x"))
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
    assert dict(list_study_types(root))["toy_sweep"] == "built-in"
    import shutil
    from simflow.project import PKG_DATA
    shutil.copytree(PKG_DATA / "study_types/toy_sweep", root / "templates/study_types/toy_sweep")
    assert dict(list_study_types(root))["toy_sweep"] == "project"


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


@pytest.mark.parametrize("data_root", [False, True])
def test_clean_hands_linked_stages_over(tmp_path, monkeypatch, data_root):
    """Trashing a run whose stage folders other runs link to moves each folder to one of
    them and re-points the rest: no link breaks, nothing reruns, the trash stays readable."""
    import json
    root = make(tmp_path, monkeypatch, "P", "S")
    if data_root:                                        # runs/ is a symlink to another disk
        toml = root / "simflow.toml"
        toml.write_text(toml.read_text().replace('data_root = ""', f'data_root = "{tmp_path / "big"}"'))
        settings.cache_clear()
    st = Study(new_study(root, "toy_sweep", "x"))
    assert (st.path / "runs").is_symlink() == data_root
    y = st.path / "study.yaml"
    s = y.read_text()
    y.write_text(s[:s.index("groups:")] + """groups:
  - label: A_base
    sweep: {mode: grid, params: {geometry.length: [2000, 3000]}}
  - label: B_eps
    overrides: {solver.eps_r: 12.0}
    sweep: {mode: grid, params: {geometry.length: [2000, 3000]}}
""")
    run_study(st)                                        # B links to A's geometry and mesh
    y.write_text(y.read_text().replace("overrides: {}", "overrides: {solver.eps_r: 11.7}", 1))
    run_study(st)                                        # new A runs link to the old A runs
    old = sorted(p for p in (st.path / "runs/A_base").iterdir() if p.name < "r005")
    assert len(old) == 2 and all((p / "geometry").is_dir() and not (p / "geometry").is_symlink()
                                 for p in old)
    moved = clean(st, include_done=True)
    assert sorted(moved) == old

    for rd in st.run_dirs():                             # every current run is whole
        for stage in ("geometry", "mesh", "solve"):
            assert (rd / stage / "STAGE.json").exists(), rd / stage
        meta = json.loads((rd / "meta.json").read_text())
        for name, info in meta["stages"].items():
            if (rd / name).is_symlink():
                assert info["status"] == "linked"
                assert (st.path / info["linked_from"]).resolve() == (rd / name).resolve()
            else:
                assert info["status"] == "done" and "linked_from" not in info
    for rd in (st.path / "_trash").glob("*/*"):          # trashed runs still resolve
        assert (rd / "geometry" / "STAGE.json").exists()

    df = run_study(st)
    assert set(df["status"]) == {"done"} and df.height == 4
    assert sum(1 for p in st.path.glob("runs/*/*/geometry") if not p.is_symlink()) == 2
