"""Design records, variants, process files and the layout backend. Bookkeeping is tested
with a pure-Python stub backend; one test uses the real ZeroHeliumKit backend."""
import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

from simflow.cli import main
from simflow.design import Design, VariantError, fork_design, new_design, resolve_variants
from simflow.index import build_index
from simflow.layout import ProcessError, load_backend, load_process
from simflow.project import settings
from simflow.scaffold import init_project

STUB = '''
"""A layout backend without geometry: a layout is {layer: [polygon, ...]}."""
import importlib.util, json, sys
from pathlib import Path

calls = []

def build(builder, params, root=None):
    path, _, fn = builder.rpartition(":")
    spec = importlib.util.spec_from_file_location("stub_design_" + str(abs(hash(path))),
                                                  Path(root) / path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    calls.append(("build", builder, dict(params)))
    return getattr(mod, fn)(**params)

def write_gds(layout, path, layer_map, top_cell, cell_names=None):
    missing = sorted(set(layout) - set(layer_map))
    if missing:
        raise ValueError(f"layer_map has no GDS layer for {', '.join(missing)}")
    if Path(path).exists():
        raise FileExistsError(path)
    data = {"top": top_cell, "layers": {str(tuple(layer_map[k])): v for k, v in layout.items()}}
    Path(path).write_text(json.dumps(data, sort_keys=True))

def preview(layout, path, labels=None):
    Path(path).write_text("png:" + ",".join(sorted(layout)))

def check(layout, layer_map, rules):
    w = (rules.get("min_feature") or {}).get("top")
    return [{"rule": "min_feature", "layer": "top", "value": 0.1, "limit": w,
             "location": (0.0, 0.0)}] if w and layout.get("thin") else []

def versions():
    return {"stub": "1"}
'''

DESIGN = '''
def build(size=10.0, layers=None, thin=False):
    d = {"top": [[0, 0], [size, 0], [size, size]]}
    for name in (layers or []):
        d[name] = [[0, 0], [1, 0], [1, 1]]
    if thin:
        d["thin"] = [[0, 0]]
    return d
'''


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMFLOW_HOME", str(tmp_path / "home"))
    r = init_project(tmp_path / "P" / "sim", "P", "CQ-S", register=False)
    (r / "stub_backend.py").write_text(STUB)
    toml = r / "simflow.toml"
    toml.write_text(toml.read_text().replace('backend = "zeroheliumkit.sim:layout_backend"',
                                             'backend = "stub_backend"'))
    proc = r / "assets" / "processes" / "example.yaml"
    proc.write_text(proc.read_text().replace("label: [63, 0]", "label: [63, 0]\n  thin:  [7, 0]"))
    settings.cache_clear()
    monkeypatch.chdir(r)
    yield r
    settings.cache_clear()


def _stub_design(root, title="chip", variants="default: {size: 10.0}\n"):
    d = new_design(root, title)
    (d.path / "design.py").write_text(DESIGN)
    (d.path / "variants.yaml").write_text(variants)
    return d


# ------------------------------------------------------------------- variants
def test_variants_inherit_and_merge():
    v = resolve_variants({"default": {"gap": 3, "res": {"L": 2000, "w": 10}},
                          "wide": {"base": "default", "gap": 6},
                          "wider": {"base": "wide", "res": {"w": 20}},
                          "bare": None})
    assert v["wide"] == {"gap": 6, "res": {"L": 2000, "w": 10}}
    assert v["wider"] == {"gap": 6, "res": {"L": 2000, "w": 20}}   # nested dicts merged
    assert v["default"] == {"gap": 3, "res": {"L": 2000, "w": 10}}  # base untouched
    assert v["bare"] == {}


@pytest.mark.parametrize("raw, msg", [
    ({"a": {"base": "b"}, "b": {"base": "a"}}, "cycle: a -> b -> a"),
    ({"a": {"base": "zz"}}, "base 'zz' is not a variant"),
    ({"a b": {}}, "variant name 'a b'"),
    ({"a": [1, 2]}, "expected a mapping of parameters"),
    ({}, "expected a mapping of variant name"),
])
def test_variant_errors(raw, msg):
    with pytest.raises(VariantError, match=msg):
        resolve_variants(raw, "v.yaml")


# ------------------------------------------------------------------- process
def test_process_loads(root):
    p = load_process(root)                       # [designs] default_process
    assert p.name == "example" and p.layers["top"] == (1, 0)
    assert p.cell_names == {"charset": "A-Za-z0-9_", "max_len": 32}
    assert p.sha256 == hashlib.sha256(p.path.read_bytes()).hexdigest()


@pytest.mark.parametrize("text, key", [
    ("layers: {}", "layers"),
    ("layers: {top: [1]}", "layers.top"),
    ("layers: {top: [1, -1]}", "layers.top"),
    ("layers: {top: [1, 0]}\nrules: {min_feature: {via: 1}}", "rules.min_feature.via"),
    ("layers: {top: [1, 0]}\nrules: {max_area: {top: 1}}", "rules.max_area"),
    ("layers: {top: [1, 0]}\nrules: {min_feature: {top: 0}}", "rules.min_feature.top"),
    ("name: other\nlayers: {top: [1, 0]}", "name"),
    ("layers: {top: [1, 0]}\ndeliverables: {cell_names: {max_len: 0}}",
     "deliverables.cell_names.max_len"),
    ("layers: {top: [1, 0]}\nlayer: {}", "layer"),
])
def test_process_errors_name_file_and_key(root, text, key):
    (root / "assets" / "processes" / "bad.yaml").write_text(text)
    with pytest.raises(ProcessError) as e:
        load_process(root, "bad")
    assert str(e.value).startswith(f"{root / 'assets' / 'processes' / 'bad.yaml'}: {key}:")


def test_processes_cli(root, capsys):
    assert main(["processes"]) == 0
    assert "(default)" in capsys.readouterr().out
    (root / "assets" / "processes" / "bad.yaml").write_text("layers: {top: [1]}")
    assert main(["processes"]) == 1
    out = capsys.readouterr().out
    assert "bad" in out and "INVALID" in out
    with pytest.raises(ProcessError, match="no process 'nope'"):
        load_process(root, "nope")


# ------------------------------------------------------------------- backend
def test_backend_errors(root):
    (root / "half_backend.py").write_text("def build(*a, **k): ...\n")
    with pytest.raises(TypeError, match="lacks write_gds, preview"):
        load_backend(root, "half_backend")
    toml = root / "simflow.toml"
    toml.write_text(toml.read_text().replace('backend = "stub_backend"', 'backend = ""'))
    settings.cache_clear()
    with pytest.raises(ValueError, match=r"no layout backend"):
        Design.open("D001").build()


# -------------------------------------------------------------- new / fork
def test_skeleton_example_is_design_001(root):
    d = Design.open("1")
    assert d.id == "CQ-D001" and d.name.endswith("_example-trap")
    assert list(d.variants()) == ["default", "wide_gap"]
    assert d.builder == f"designs/{d.name}/design.py:build"
    preset = (root / "templates" / "configs" / "design" / "example_trap.yaml").read_text()
    assert f"builder: designs/{d.name}/design.py:build" in preset
    assert not (root / "designs" / "_example_trap").exists()


def test_new_and_fork(root, capsys):
    d = _stub_design(root, "charge qubit", "default: {size: 5}\nbig: {base: default, size: 50}\n")
    assert d.id == "CQ-D002" and d.meta["status"] == "draft" and d.meta["parent"] is None
    assert (d.path / "design.ipynb").exists() and "{{" not in (d.path / "design.ipynb").read_text()
    assert main(["design", "fork", "D002", "charge qubit v2", "--tags", "v2"]) == 0
    assert "(from CQ-D002)" in capsys.readouterr().out
    f = Design.open("D003")
    assert f.meta["parent"] == "CQ-D002" and f.meta["tags"] == ["v2"]
    assert (f.path / "design.py").read_text() == DESIGN
    assert f.variants() == d.variants()
    assert "CQ-D002" not in (f.path / "README.md").read_text().split("---")[2]  # fresh README
    df = build_index(root, "design")
    assert df.filter(df["id"] == "CQ-D003")["parent"].item() == "CQ-D002"
    assert "default, big" in (root / "designs" / "INDEX.md").read_text()


# --------------------------------------------------------------------- build
def test_build(root, tmp_path):
    d = _stub_design(root, variants="default: {size: 5}\nbig: {base: default, size: 50}\n"
                                    "thin: {base: default, thin: true}\n")
    rec = d.build()
    assert sorted(p.name for p in d.build_dir.iterdir()) == [
        "big.gds", "big.png", "build.yaml", "default.gds", "default.png", "thin.gds", "thin.png"]
    gds = json.loads((d.build_dir / "default.gds").read_text())
    assert gds["top"] == "CQ_D002_default" and "(1, 0)" in gds["layers"]   # layer map applied
    e = rec["variants"]["big"]
    assert e["params"] == {"size": 50} and e["sha256"] == hashlib.sha256(
        (d.build_dir / "big.gds").read_bytes()).hexdigest()
    assert rec["process"]["name"] == "example" and rec["versions"] == {"stub": "1"}
    assert rec["variants"]["default"]["violations"] == []
    assert rec["variants"]["thin"]["violations"][0]["rule"] == "min_feature"

    # rebuild one variant: same bytes, other variants' records kept
    (d.path / "variants.yaml").write_text("default: {size: 5}\nbig: {base: default, size: 60}\n"
                                          "thin: {base: default, thin: true}\n")
    rec2 = d.build(["default"])
    assert rec2["variants"]["default"]["sha256"] == rec["variants"]["default"]["sha256"]
    assert rec2["variants"]["big"]["params"] == {"size": 50}   # untouched until rebuilt
    with pytest.raises(VariantError, match=r"no variant\(s\) \['nope'\]"):
        d.build(["nope"])
    assert not list(d.build_dir.glob(".*tmp*"))


def test_build_picks_up_edits_and_needs_layers_in_process(root):
    d = _stub_design(root, variants="default: {layers: [mystery]}\n")
    with pytest.raises(ValueError, match="no GDS layer for mystery"):
        d.build()
    (d.path / "variants.yaml").write_text("default: {}\n")
    (d.path / "design.py").write_text(DESIGN.replace("size=10.0", "size=7.0"))
    assert d.build()["variants"]["default"]["params"] == {}
    assert json.loads((d.build_dir / "default.gds").read_text())["layers"]["(1, 0)"][1] == [7.0, 0]


def test_build_dir_under_data_root(root, tmp_path):
    toml = root / "simflow.toml"
    toml.write_text(toml.read_text().replace('data_root = ""', f'data_root = "{tmp_path / "big"}"'))
    settings.cache_clear()
    d = _stub_design(root)
    assert main(["design", "build", d.id, "--no-preview"]) == 0
    assert d.build_dir.is_symlink()
    assert (tmp_path / "big" / "designs" / d.name / "build" / "default.gds").exists()
    assert not (d.build_dir / "default.png").exists()


# -------------------------------------------------------------- real backend
@pytest.mark.skipif(importlib.util.find_spec("zeroheliumkit") is None,
                    reason="zeroheliumkit not installed")
def test_zhk_backend_builds_example(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMFLOW_HOME", str(tmp_path / "home"))
    r = init_project(tmp_path / "Z" / "sim", "Z", "Z-S", register=False)
    monkeypatch.chdir(r)
    try:
        d = Design.open("1")
        rec = d.build()
        first = {v: e["sha256"] for v, e in rec["variants"].items()}
        assert set(first) == {"default", "wide_gap"} and first["default"] != first["wide_gap"]
        assert rec["versions"]["zeroheliumkit"]
        assert all(e["violations"] == [] for e in rec["variants"].values())
        assert {v: e["sha256"] for v, e in d.build()["variants"].items()} == first  # byte-identical
        assert (d.build_dir / "default.png").stat().st_size > 1000
        proc = r / "assets" / "processes" / "nowafer.yaml"
        proc.write_text("layers: {top: [1, 0]}\n")
        with pytest.raises(ValueError, match="wafer"):
            d.build(process="nowafer")
    finally:
        settings.cache_clear()
