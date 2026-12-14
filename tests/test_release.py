"""Releasing tapeouts (fab package, frozen source, manifest) and verifying them."""
import csv
import hashlib
import importlib.util
import os
import shutil
import subprocess

import pytest
import yaml

from simflow.cli import main
from simflow.design import new_design
from simflow.project import settings
from simflow.release import ReleaseError, env_lock, preflight, release, used_by, verify
from simflow.scaffold import init_project
from simflow.tapeout import Tapeout, fork_tapeout, new_tapeout
from test_tapeouts import BAD, DESIGN, DIES, GOOD, STUB

STUB_DIFF = STUB + '''
import os
_write = write_gds
def write_gds(layout, path, layer_map, top_cell, cell_names=None):
    _write(layout, path, layer_map, top_cell, cell_names)
    if os.environ.get("STUB_SALT"):                 # other bytes, as a new library might give
        Path(path).write_text(Path(path).read_text() + os.environ["STUB_SALT"])

def diff(a, b, png=None):
    return {"1/0": float(os.environ.get("STUB_XOR", "0"))}
'''

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")


def git(root, *args):
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


@pytest.fixture
def root(tmp_path, monkeypatch):
    for k, v in {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
                 "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
                 "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
                 "SIMFLOW_HOME": str(tmp_path / "home")}.items():
        monkeypatch.setenv(k, v)
    r = init_project(tmp_path / "P" / "sim", "P", "CQ-S", register=False)
    (r / "stub_tape.py").write_text(STUB_DIFF)
    toml = r / "simflow.toml"
    toml.write_text(toml.read_text().replace('backend = "zeroheliumkit.sim:layout_backend"',
                                             'backend = "stub_tape"'))
    settings.cache_clear()
    monkeypatch.chdir(r)
    d = new_design(r, "square")                                   # CQ-D002
    (d.path / "design.py").write_text(DESIGN)
    (d.path / "variants.yaml").write_text("default: {size: 10}\nbig: {base: default, size: 20}\n"
                                          "odd: {layer: mystery}\n")
    t = new_tapeout(r, "run 1")                                   # CQ-T001
    (t.path / "tapeout.yaml").write_text(GOOD)
    (t.path / "dies.py").write_text(DIES)
    yield r
    settings.cache_clear()


def commit(root, msg="work"):
    if not (root.parent / ".git").exists():
        git(root.parent, "init", "-q")
    git(root.parent, "add", "-A")
    git(root.parent, "commit", "-qm", msg)


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


# ------------------------------------------------------------------ refusals
@needs_git
def test_refuses_without_git_dirty_untracked_or_failing(root):
    t = Tapeout.open("T001")
    assert any("not in a git repository" in p for p in preflight(t))
    git(root.parent, "init", "-q")
    problems = preflight(t)
    assert any("git tree is not clean" in p for p in problems)
    assert "assets/processes/example.yaml is not tracked by git" in problems
    assert "stub_tape.py is not tracked by git" in problems          # the backend, in the project
    commit(root)
    assert preflight(t) == []
    (root / "components" / "electrodes.py").write_text("# edited\n")
    assert any("git tree is not clean" in p and "electrodes.py" in p for p in preflight(t))
    git(root, "checkout", "-q", "--", ".")
    (t.path / "tapeout.yaml").write_text(BAD)
    commit(root)
    with pytest.raises(ReleaseError, match="q1 overlaps q2"):
        release(t, lock=False)
    assert not (t.path / "fab").exists() and not (t.path / "release").exists()


# -------------------------------------------------------------------- release
@needs_git
def test_release(root):
    t = Tapeout.open("T001")
    commit(root)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True,
                          text=True).stdout.strip()
    m = release(t, "submitted to FabX, run 12", lock=False)
    fab = t.path / "fab"
    assert sorted(p.name for p in fab.iterdir()) == [
        "CQ-T001_A.gds", "CQ-T001_A.png", "CQ-T001_B.gds", "CQ-T001_B.png",
        "CQ-T001_dies.csv", "CQ-T001_layers.csv"]
    rows = list(csv.DictReader(open(fab / "CQ-T001_dies.csv")))
    assert [r["die"] for r in rows] == ["A", "B"]
    assert rows[0] == {"die": "A", "file": "CQ-T001_A.gds", "top_cell": "CQ_T001_A",
                       "width_um": "100.0", "height_um": "100.0",
                       "sha256": sha(fab / "CQ-T001_A.gds")}
    layers = list(csv.DictReader(open(fab / "CQ-T001_layers.csv")))
    assert {"name": "top", "layer": "1", "datatype": "0"} in layers

    assert m["git_commit"] == head and m["git_dirty"] is False
    assert m["note"] == "submitted to FabX, run 12" and m["process"]["name"] == "example"
    assert m["fab_package"]["files"] == {p.name: sha(p) for p in fab.iterdir()}
    assert m["dies"]["A"]["placements"]["q2"]["params"] == {"size": 20}
    assert m["dies"]["A"]["frame"]["params"]["label"] == "CQ-T001-A"
    assert m["versions"]["stub"] == "1" and m["versions"]["simflow"]
    src = sorted(m["source"])
    t_rel = t.path.relative_to(root).as_posix()
    d_rel = f"designs/{next((root / 'designs').glob('CQ-D002_*')).name}"
    for f in ["simflow.toml", "assets/processes/example.yaml", "components/electrodes.py",
              "stub_tape.py", f"{d_rel}/design.py", f"{d_rel}/variants.yaml",
              f"{t_rel}/tapeout.yaml", f"{t_rel}/dies.py"]:
        assert f in src, f
    assert not any(s.endswith(".ipynb") or "/build/" in s for s in src)
    assert not any("example-trap" in s for s in src)                 # unused design left out
    on_disk = yaml.safe_load((t.path / "release" / "manifest.yaml").read_text())
    assert on_disk["source"] == m["source"]

    assert all(not os.access(p, os.W_OK) for p in fab.iterdir())
    assert all(not os.access(p, os.W_OK) for p in (t.path / "release").rglob("*") if p.is_file())
    meta = Tapeout.open("T001").meta
    assert meta["status"] == "released" and meta["release_note"] == "submitted to FabX, run 12"
    assert "# draft | released" in (t.path / "README.md").read_text()   # comment kept

    with pytest.raises(ReleaseError, match="only a draft can be released"):
        release(t, lock=False)
    out = subprocess.run(["git", "status", "--porcelain"], cwd=root, capture_output=True,
                         text=True).stdout
    assert "fab" not in out and "release/" in out                    # fab/ is gitignored


@needs_git
def test_fab_package_follows_process_deliverables(root, tmp_path):
    proc = root / "assets" / "processes" / "example.yaml"
    proc.write_text(proc.read_text().replace(
        "deliverables:                   # what the fab wants (used by tapeout releases)\n",
        "deliverables:\n  gds_name: \"{project}-{die}.gds\"\n  top_cell: \"TOP_{die}\"\n"
        "  die_list: {name: dies.csv, columns: [file, sha256]}\n"
        "  layer_map: {name: \"{tapeout}.map.csv\", columns: [layer, datatype, name]}\n"))
    toml = root / "simflow.toml"
    toml.write_text(toml.read_text().replace('data_root = ""', f'data_root = "{tmp_path / "big"}"'))
    settings.cache_clear()
    commit(root)
    t = Tapeout.open("T001")
    m = release(t, lock=False)
    assert (t.path / "fab").is_symlink()
    fab = tmp_path / "big" / "tapeouts" / t.name / "fab"
    assert sorted(p.name for p in fab.iterdir()) == ["CQ-T001.map.csv", "P-A.gds", "P-A.png",
                                                    "P-B.gds", "P-B.png", "dies.csv"]
    assert (fab / "dies.csv").read_text().splitlines()[0] == "file,sha256"
    assert (fab / "CQ-T001.map.csv").read_text().splitlines()[0] == "layer,datatype,name"
    assert m["dies"]["B"]["top_cell"] == "TOP_B"
    assert verify(t)["ok"]


def test_deliverables_are_validated(root):
    from simflow.layout import ProcessError, load_process
    bad = root / "assets" / "processes" / "bad.yaml"
    for text, key in [("deliverables: {gds_name: '{fab}.gds'}", "deliverables.gds_name"),
                      ("deliverables: {die_list: {columns: [colour]}}", "deliverables.die_list.columns"),
                      ("deliverables: {layer_map: {format: xlsx}}", "deliverables.layer_map.format"),
                      ("deliverables: {reticle: 1}", "deliverables")]:
        bad.write_text("layers: {top: [1, 0]}\n" + text)
        with pytest.raises(ProcessError, match=f"bad.yaml: {key}:"):
            load_process(root, "bad")


# --------------------------------------------------------------------- verify
@needs_git
def test_verify(root, monkeypatch):
    t = Tapeout.open("T001")
    commit(root)
    release(t, lock=False)
    commit(root, "release")
    assert verify(t) == {"ok": True, "problems": [], "notes": []}
    assert verify(t, rebuild=True)["ok"]

    # live edits don't touch the release; they're noted
    (root / "components" / "electrodes.py").write_text("# moved on\n")
    r = verify(t, rebuild=True)
    assert r["ok"] and r["notes"] == ["components/electrodes.py changed since the release "
                                      "(the release keeps its copy)"]
    git(root, "checkout", "-q", "--", ".")

    # other bytes, same geometry (e.g. a new gdstk): accepted with a note
    monkeypatch.setenv("STUB_SALT", "x")
    r = verify(t, rebuild=True)
    assert r["ok"] and "different bytes but the same geometry" in r["notes"][0]
    monkeypatch.setenv("STUB_XOR", "2.5")
    r = verify(t, rebuild=True)
    assert not r["ok"] and "XOR area per layer {'1/0': 2.5}" in r["problems"][0]
    monkeypatch.delenv("STUB_SALT")
    monkeypatch.delenv("STUB_XOR")

    gds = t.path / "fab" / "CQ-T001_A.gds"
    gds.chmod(0o644)
    gds.write_text("tampered")
    frozen = next((t.path / "release" / "source").rglob("design.py"))
    frozen.chmod(0o644)
    frozen.write_text("# tampered\n")
    r = verify(t)
    assert r["problems"] == ["fab/CQ-T001_A.gds: sha256 differs from the manifest",
                             f"release/source/{frozen.relative_to(t.path / 'release' / 'source')}: "
                             f"sha256 differs from the manifest"]
    (t.path / "fab" / "CQ-T001_B.gds").unlink()
    assert any("CQ-T001_B.gds is missing" in p for p in verify(t)["problems"])
    with pytest.raises(ReleaseError, match="has no release"):
        verify(fork_tapeout(root, "T001", "run 2"))


# --------------------------------------------------------- fork, used_by, CLI
@needs_git
def test_fork_used_by_and_cli(root, capsys):
    commit(root)
    assert main(["tapeout", "release", "1", "--note", "run 12"]) == 0
    out = capsys.readouterr().out
    assert "CQ-T001 released" in out and "CQ-T001_A.gds" in out and "git add tapeouts/" in out
    assert main(["verify", "1"]) == 0
    assert "CQ-T001: OK" in capsys.readouterr().out
    assert main(["tapeout", "release", "1"]) == 1
    assert "only a draft" in capsys.readouterr().out

    assert main(["tapeout", "fork", "1", "run 2"]) == 0
    t2 = Tapeout.open("T002")
    assert t2.meta["parent"] == "CQ-T001" and t2.meta["status"] == "draft"
    assert (t2.path / "tapeout.yaml").read_text() == GOOD and os.access(t2.path / "tapeout.yaml", os.W_OK)
    assert not (t2.path / "release").exists()

    uses = used_by(root, "CQ-D002")
    assert [u["ref"] for u in uses] == ["CQ-T001-A/q1", "CQ-T001-A/q2", "CQ-T001-B/q1"]
    assert uses[1]["variant"] == "big" and uses[1]["params"] == {"size": 20}
    assert main(["design", "used-in", "D002"]) == 0
    assert "CQ-T001-A/q2" in capsys.readouterr().out
    assert main(["design", "used-in", "D001"]) == 0
    assert "in no released tapeout" in capsys.readouterr().out
    assert main(["verify", "2"]) == 1


def test_env_lock():
    method, text = env_lock()
    assert method in ("conda list --explicit", "pip freeze") and text.strip()


# ------------------------------------------------------------------ real ZHK
@needs_git
@pytest.mark.skipif(importlib.util.find_spec("zeroheliumkit") is None,
                    reason="zeroheliumkit not installed")
def test_zhk_release_and_rebuild(tmp_path, monkeypatch):
    for k, v in {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
                 "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
                 "GIT_CONFIG_GLOBAL": os.devnull, "SIMFLOW_HOME": str(tmp_path / "home")}.items():
        monkeypatch.setenv(k, v)
    r = init_project(tmp_path / "Z" / "sim", "Z", "Z-S", register=False)
    monkeypatch.chdir(r)
    try:
        t = new_tapeout(r, "first run")
        commit(r)
        m = release(t, "test", lock=False)
        assert m["versions"]["zeroheliumkit"] and m["dies"]["A"]["top_cell"] == "Z_T001_A"
        commit(r, "release")
        (r / "components" / "electrodes.py").write_text(
            (r / "components" / "electrodes.py").read_text().replace("Circle(radius)",
                                                                     "Circle(radius * 1.2)"))
        res = verify(t, rebuild=True)          # from the frozen components, not the edited ones
        assert res["ok"], res
        assert res["notes"] == ["components/electrodes.py changed since the release "
                                "(the release keeps its copy)"]
    finally:
        settings.cache_clear()
