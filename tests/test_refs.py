"""Study configs that refer to design records (`ref: CQ-D002:big`) and to released tapeout
placements (`ref: CQ-T001-A/q2`): resolution, reruns on edits, frozen releases."""
import os
import shutil
import subprocess

import pytest
import yaml

from simflow import Study, run_study
from simflow.config import compose
from simflow.design import new_design
from simflow.project import settings
from simflow.refs import RefError, resolve_section
from simflow.release import release
from simflow.scaffold import init_project, new_study
from simflow.tapeout import new_tapeout
from test_tapeouts import DIES, GOOD, STUB

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")

# a design whose result depends on its own code and on components/shapes.py
DESIGN = '''
from components.shapes import area


def build(size=10.0, layer="top"):
    return {"layers": {layer: [[[0, 0], [size, 0], [size, size], [0, size]]]},
            "anchors": {"center": [size / 2, size / 2], "corner": [0, 0]},
            "area": area(size)}
'''

# a design stage that builds from cfg["builder"] under cfg["_root"], fingerprinted by the
# builder file and components/shapes.py (like ZHK's design stage, in a few lines)
PIPELINE = '''
import hashlib, importlib.util, json, sys
from pathlib import Path
from omegaconf import OmegaConf
from simflow import Pipeline, Stage


def _plain(cfg):
    return OmegaConf.to_container(cfg) if not isinstance(cfg, dict) else cfg


def design(cfg, inputs, out):
    cfg = _plain(cfg)
    root = Path(cfg["_root"])
    path, _, fn = cfg["builder"].rpartition(":")
    sys.path.insert(0, str(root))
    for m in [k for k in sys.modules if k == "components" or k.startswith("components.")]:
        del sys.modules[m]
    try:
        spec = importlib.util.spec_from_file_location("refdemo_" + str(abs(hash(str(root / path)))),
                                                      root / path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(str(root))
    res = getattr(mod, fn)(**(cfg.get("params") or {}))
    (out / "design.json").write_text(json.dumps(res))
    return {"area": res["area"], "root": str(root)}


def fingerprint(cfg):
    cfg = _plain(cfg)
    root = Path(cfg["_root"])
    h = hashlib.sha256((root / cfg["builder"].rpartition(":")[0]).read_bytes())
    h.update((root / "components" / "shapes.py").read_bytes())
    return h.hexdigest()


PIPE = Pipeline([Stage("design", design, section="design", fingerprint=fingerprint)])
'''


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
    (r / "stub_tape.py").write_text(STUB)
    toml = r / "simflow.toml"
    toml.write_text(toml.read_text().replace('backend = "zeroheliumkit.sim:layout_backend"',
                                             'backend = "stub_tape"'))
    settings.cache_clear()
    monkeypatch.chdir(r)
    (r / "components" / "shapes.py").write_text("def area(s):\n    return s * s\n")
    (r / "pipelines" / "refdemo.py").write_text(PIPELINE)
    (r / "templates" / "configs" / "design" / "square.yaml").write_text("ref: CQ-D002\n")
    d = new_design(r, "square")                                   # CQ-D002
    (d.path / "design.py").write_text(DESIGN)
    (d.path / "variants.yaml").write_text("default: {size: 10}\nbig: {base: default, size: 20}\n")
    t = new_tapeout(r, "run 1")                                   # CQ-T001: q2 = CQ-D002:big
    (t.path / "tapeout.yaml").write_text(GOOD)
    (t.path / "dies.py").write_text(DIES)
    git(r.parent, "init", "-q")
    git(r.parent, "add", "-A")
    git(r.parent, "commit", "-qm", "init")
    release(t, lock=False)
    yield r
    settings.cache_clear()


def test_resolve(root):
    d = next((root / "designs").glob("CQ-D002_*")).name
    t = next((root / "tapeouts").glob("CQ-T001_*")).name
    r = resolve_section(root, {"ref": "CQ-D002"})
    assert r == {"builder": f"designs/{d}/design.py:build", "params": {"size": 10},
                 "_ref": "CQ-D002:default"}
    assert resolve_section(root, {"ref": "D002", "variant": "big"})["params"] == {"size": 20}
    r = resolve_section(root, {"ref": "CQ-D002:big", "params": {"layer": "via"},
                               "fingerprint_files": ["x.csv"]})
    assert r["params"] == {"size": 20, "layer": "via"} and r["fingerprint_files"] == ["x.csv"]
    r = resolve_section(root, {"ref": "CQ-T001-A/q2"})
    assert r == {"builder": f"designs/{d}/design.py:build", "params": {"size": 20},
                 "_ref": "CQ-T001-A/q2", "_source": f"tapeouts/{t}/release/source"}

    for sec, msg in [
        ({"ref": "CQ-D002:big", "variant": "default"}, "disagree"),
        ({"ref": "CQ-D002", "variant": "huge"}, "no variant 'huge'"),
        ({"ref": "CQ-D009"}, "0 matches"),
        ({"ref": "CQ-D002", "builder": "x.py:build"}, "either `ref` or `builder`"),
        ({"ref": "CQ-S001"}, "not a study"),
        ({"ref": "CQ-T001-A"}, "name a placement"),
        ({"ref": "CQ-T001-A/q2", "params": {"size": 1}}, "exactly what was fabricated"),
        ({"ref": "CQ-T001-C/q1"}, "no die 'C'"),
        ({"ref": "CQ-T001-A/q7"}, r"no placement 'q7' \(placements: q1, q2\)"),
        ({"ref": "XX-D001"}, "ID prefixes"),
        ({"ref": "007"}, "ID prefixes"),                         # no letters: which kind?
    ]:
        with pytest.raises(RefError, match=msg):
            resolve_section(root, sec, "design")
    t2 = new_tapeout(root, "draft")
    with pytest.raises(RefError, match="CQ-T002 is not released"):
        resolve_section(root, {"ref": "CQ-T002-A/t1"})
    assert t2


def test_compose_resolves_after_overrides(root):
    base = {"design": "templates/configs/design/square.yaml"}
    cfg = compose(root, base, {"design.ref": "CQ-D002:big", "design.params.size": 3})
    assert cfg.design.params.size == 3 and cfg.design._ref == "CQ-D002:big"
    assert "ref" not in cfg.design


def _study(root, refs):
    st = Study(new_study(root, "toy_sweep", "refs"))
    (st.path / "study.yaml").write_text(yaml.safe_dump({
        "pipeline": "pipelines.refdemo:PIPE",
        "base": {"design": "templates/configs/design/square.yaml"},
        "run_name": "{design.ref}",
        "groups": [{"label": "A", "sweep": {"params": {"design.ref": refs}}}]}))
    return st


def _results(df):
    cur = df.filter(df["current"])
    return dict(zip(cur["design._ref"], cur["res.area"]))


def test_edits_rerun_live_refs_and_never_released_ones(root):
    st = _study(root, ["CQ-D002", "CQ-D002:big", "CQ-T001-A/q2"])
    df = run_study(st)
    assert set(df["status"]) == {"done"}
    assert _results(df) == {"CQ-D002:default": 100, "CQ-D002:big": 400, "CQ-T001-A/q2": 400}
    rd = next(d for d in st.run_dirs() if "T001" in d.name)
    cfg = yaml.safe_load((rd / "config.yaml").read_text())
    assert cfg["design"]["_source"].endswith("/release/source") and "ref" not in cfg["design"]
    summary = yaml.safe_load((rd / "design" / "summary.json").read_text())
    assert summary["root"].endswith("/release/source")        # built from the frozen copy
    released_at = df.filter(df["design._ref"] == "CQ-T001-A/q2")["finished"].item()

    # a variant edit changes that variant's params: a new point, run; nothing else reruns
    d = next((root / "designs").glob("CQ-D002_*"))
    (d / "variants.yaml").write_text("default: {size: 12}\nbig: {base: default, size: 20}\n")
    df = run_study(st)
    assert _results(df) == {"CQ-D002:default": 144, "CQ-D002:big": 400, "CQ-T001-A/q2": 400}

    # editing code the design imports reruns the live refs, never the released one
    (root / "components" / "shapes.py").write_text("def area(s):\n    return s * s + 1\n")
    (d / "design.py").write_text(DESIGN + "\n# edited\n")
    df = run_study(st)
    assert _results(df) == {"CQ-D002:default": 145, "CQ-D002:big": 401, "CQ-T001-A/q2": 400}
    assert df.filter(df["design._ref"] == "CQ-T001-A/q2")["finished"].item() == released_at
