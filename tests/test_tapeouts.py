"""Tapeout records: tapeout.yaml, frames, placement, checks, per-die GDS and previews.
Bookkeeping and checks use a pure-Python stub backend; one test uses ZeroHeliumKit."""
import hashlib
import importlib.util
import json
import math

import pytest
import yaml

from simflow.cli import main
from simflow.design import new_design
from simflow.index import build_index
from simflow.project import settings
from simflow.scaffold import init_project
from simflow.tapeout import Tapeout, TapeoutError, new_tapeout, top_cell_name

STUB = r'''
"""Layout backend stub. A layout: {"cells": {name: cell}, "top": str|None};
a cell: {"layers": {layer: [polygon]}, "anchors": {name: [x, y]}, "params": {...}}."""
import copy, importlib.util, json, math
from pathlib import Path

def build(builder, params, root=None):
    path, _, fn = builder.rpartition(":")
    if path.endswith(".py"):
        spec = importlib.util.spec_from_file_location("stub_" + str(abs(hash(path))),
                                                      Path(root) / path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    else:
        mod = importlib.import_module(path)
    cell = getattr(mod, fn)(**params)
    cell["params"] = dict(params)
    return {"cells": {"": cell}, "top": None}

def anchors(layout):
    out = {}
    for n, c in layout["cells"].items():
        for a, xy in c["anchors"].items():
            out[f"{n}/{a}" if n and n != "frame" else a] = tuple(xy)
    return out

def place(layout, anchor, at, rot=0, mirror=False, namespace=""):
    (name, cell), = layout["cells"].items()
    px, py = cell["anchors"][anchor]
    c, s = math.cos(math.radians(rot)), math.sin(math.radians(rot))
    def tf(x, y):
        x, y = x - px, y - py
        if mirror:
            y = -y
        return [round(c * x - s * y + at[0], 9), round(s * x + c * y + at[1], 9)]
    cell = copy.deepcopy(cell)
    cell["layers"] = {k: [[tf(*p) for p in poly] for poly in v] for k, v in cell["layers"].items()}
    cell["anchors"] = {k: tf(*v) for k, v in cell["anchors"].items()}
    return {"cells": {namespace: cell}, "top": None}

def footprint(layout, margin=0, mode="bbox"):
    pts = [p for c in layout["cells"].values() for k, v in c["layers"].items()
           if not k.startswith("_") for poly in v for p in poly]
    if not pts:
        return []
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    x0, y0, x1, y1 = min(xs) - margin, min(ys) - margin, max(xs) + margin, max(ys) + margin
    return [[(x0, y0), (x1, y0), (x1, y1), (x0, y1)]]

def usable_area(frame):
    (cell,) = frame["cells"].values()
    if "_usable" not in cell["layers"]:
        raise ValueError("the frame has no usable area")
    return [cell["layers"]["_usable"][0]]

def compose(frame, placed, top_cell):
    (fcell,) = frame["cells"].values()
    cells = {"frame": fcell}
    for p in placed:
        for n, c in p["cells"].items():
            if n in cells:
                raise ValueError(f"two cells are named {n!r}")
            cells[n] = c
    return {"cells": cells, "top": top_cell}

def cell_names(layout, top_cell):
    return sorted(f"{top_cell}_{n}" for n in layout["cells"]) + [top_cell]

def check(layout, layer_map, rules):
    out = []
    for n, c in sorted(layout["cells"].items()):
        for k in sorted(c["layers"]):
            if not k.startswith("_") and k not in layer_map:
                out.append({"rule": "layer_map", "layer": k, "value": None, "limit": None,
                            "location": (0.0, 0.0)})
    return out

def write_gds(layout, path, layer_map, top_cell, cell_names=None):
    if Path(path).exists():
        raise FileExistsError(path)
    data = {"top": top_cell, "cells": {n: {str(layer_map[k]): v for k, v in c["layers"].items()
                                           if not k.startswith("_")} | {"params": c["params"]}
                                       for n, c in sorted(layout["cells"].items())}}
    Path(path).write_text(json.dumps(data, sort_keys=True))

def preview(layout, path, labels=None):
    Path(path).write_text(json.dumps(sorted(labels or {})))

def versions():
    return {"stub": "1"}
'''

DESIGN = '''
def build(size=10.0, layer="top"):
    return {"layers": {layer: [[[0, 0], [size, 0], [size, size], [0, size]]]},
            "anchors": {"center": [size / 2, size / 2], "corner": [0, 0]}}
'''

DIES = '''
def frame(size=100.0, lane=10.0, label=""):
    s, l = size, lane
    return {"layers": {"frame": [[[0, 0], [s, 0], [s, s], [0, s]]],
                       "_usable": [[[l, l], [s - l, l], [s - l, s - l], [l, s - l]]]},
            "anchors": {"center": [s / 2, s / 2]}, "label": label}
'''

GOOD = '''
process: example
margin: 1
dies:
  A:
    frame: {builder: "dies.py:frame", params: {size: 100, label: "{ref}"}}
    place:
      q1: {design: CQ-D002, variant: default, anchor: center, at: [20, 50]}
      q2: {design: D002, variant: big, anchor: corner, at: [50, 40], rot: 90}   # x 30..50
  B:
    frame: {builder: "dies.py:frame", params: {size: 60}}
    place:
      q1: {design: CQ-D002, anchor: center, at: [30, 30], mirror: true}
'''


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMFLOW_HOME", str(tmp_path / "home"))
    r = init_project(tmp_path / "P" / "sim", "P", "CQ-S", register=False)
    (r / "stub_tape.py").write_text(STUB)
    toml = r / "simflow.toml"
    toml.write_text(toml.read_text().replace('backend = "zeroheliumkit.sim:layout_backend"',
                                             'backend = "stub_tape"'))
    settings.cache_clear()
    monkeypatch.chdir(r)
    d = new_design(r, "square")                                   # CQ-D002
    (d.path / "design.py").write_text(DESIGN)
    (d.path / "variants.yaml").write_text("default: {size: 10}\nbig: {base: default, size: 20}\n"
                                          "odd: {layer: mystery}\n")
    yield r
    settings.cache_clear()


def _tapeout(root, text=GOOD, title="run 1"):
    t = new_tapeout(root, title)
    (t.path / "tapeout.yaml").write_text(text)
    (t.path / "dies.py").write_text(DIES)
    return t


def test_new_tapeout_from_template(root):
    t = new_tapeout(root, "fab run 12", ["nb"])
    assert t.id == "CQ-T001" and t.meta["status"] == "draft" and t.meta["process"] == "example"
    spec = yaml.safe_load((t.path / "tapeout.yaml").read_text())
    assert spec["process"] == "example"
    assert spec["dies"]["A"]["place"]["t1"]["design"] == "CQ-D001"   # the skeleton's example
    for f in t.path.rglob("*"):
        if f.is_file():
            assert "{{" not in f.read_text(), f
    df = build_index(root, "tapeout")
    assert df.select("id", "process").row(0) == ("CQ-T001", "example")
    assert "| Process | Fab |" in (root / "tapeouts" / "INDEX.md").read_text()


def test_build(root):
    t = _tapeout(root)
    assert t.check() == []
    rec = t.build()
    files = sorted(p.name for p in t.build_dir.iterdir())
    assert files == ["A.gds", "A.png", "B.gds", "B.png", "build.yaml"]
    a = rec["dies"]["A"]
    assert a["top_cell"] == "CQ_T001_A" and a["size"] == [100.0, 100.0]
    assert a["sha256"] == hashlib.sha256((t.build_dir / "A.gds").read_bytes()).hexdigest()
    assert a["placements"]["q2"] == {
        "design": "CQ-D002", "variant": "big", "params": {"size": 20}, "anchor": "corner",
        "at": [50.0, 40.0], "rot": 90.0, "mirror": False,
        "footprint": [[[29.0, 39.0], [51.0, 39.0], [51.0, 61.0], [29.0, 61.0]]]}
    gds = json.loads((t.build_dir / "A.gds").read_text())
    assert sorted(gds["cells"]) == ["frame", "q1", "q2"]
    assert gds["cells"]["frame"]["params"] == {"size": 100, "label": "CQ-T001-A"}   # {ref}
    assert json.loads((t.build_dir / "A.png").read_text()) == ["q1", "q2"]       # labels
    assert rec["dies"]["B"]["placements"]["q1"]["variant"] == "default"
    assert rec["process"]["name"] == "example" and rec["versions"] == {"stub": "1"}

    before = (t.build_dir / "A.gds").read_bytes()
    rec2 = t.build(["B"], preview=False)                  # one die; A's record kept
    assert (t.build_dir / "A.gds").read_bytes() == before
    assert rec2["dies"]["A"]["sha256"] == a["sha256"]
    with pytest.raises(TapeoutError, match="no die 'C'"):
        t.build(["C"])


BAD = '''
process: example
margin: 1
dies:
  A:
    frame: {builder: "dies.py:frame", params: {size: 100}}
    place:
      q1: {design: CQ-D002, anchor: center, at: [30, 50]}
      q2: {design: CQ-D002, anchor: center, at: [35, 50]}       # overlaps q1
      q3: {design: CQ-D002, anchor: center, at: [5, 5]}         # outside the usable area
      q4: {design: CQ-D002, anchor: port9, at: [70, 70]}        # no such anchor
      q5: {design: CQ-D002, variant: odd, anchor: center, at: [70, 30]}   # layer not in process
  B:
    frame: {builder: "dies.py:frame", params: {size: 100}}
    place:
      a_very_long_placement_name: {design: CQ-D002, anchor: center, at: [50, 50]}
'''


def test_every_problem_reported_and_nothing_written(root):
    t = _tapeout(root, BAD)
    problems = t.check()
    text = "\n".join(problems)
    assert "CQ-T001-A: q1 overlaps q2" in text
    assert "CQ-T001-A: q3 is not inside the die's usable area" in text
    assert "CQ-T001-A/q4: CQ-D002:default has no anchor 'port9' (anchors: center, corner)" in text
    assert "CQ-T001-A: layer 'mystery' is not in process 'example'" in text
    assert "CQ-T001-B: cell name 'CQ_T001_B_a_very_long_placement_name' is 36 characters (max 32)" in text
    assert len(problems) == 5
    with pytest.raises(TapeoutError) as e:
        t.build()
    assert e.value.problems == problems
    assert not t.build_dir.exists()                       # checks come before any file


def test_spec_problems_reported_together(root):
    t = _tapeout(root, '''
process: example
margin: -1
color: red
dies:
  A-1:
    frame: {builder: frame_without_colon}
    place:
      q-1: {design: CQ-D099, at: [1]}
      q2: {design: CQ-D002, variant: nope, at: [1, 2], rot: left, mirror: 1, size: 3}
      q3: {at: [1, 2], anchor: 7}
  B:
    frame: {builder: "dies.py:frame", params: {label: "{die} {oops}"}}
''')
    problems = t.check()
    expected = [
        "unknown key(s) ['color']",
        "margin: expected a number >= 0, got -1",
        "dies.A-1: die names are letters and digits",
        "dies.A-1.frame: expected {builder: 'dies.py:function'",
        "dies.A-1.place.q-1: placement names are letters, digits and _",
        "dies.A-1.place.q-1.at: expected [x, y], got [1]",
        "dies.A-1.place.q-1.design: no design 'CQ-D099'",
        "dies.A-1.place.q2: unknown key(s) ['size']",
        "dies.A-1.place.q2.rot: expected degrees, got 'left'",
        "dies.A-1.place.q2.mirror: expected true or false, got 1",
        "dies.A-1.place.q2.variant: CQ-D002 has no variant 'nope'",
        "dies.A-1.place.q3.anchor: expected an anchor name, got 7",
        "dies.A-1.place.q3.design: missing (a design ID such as CQ-D001)",
        "dies.B.frame.params.label: '{die} {oops}': only {tapeout}, {die} and {ref}",
    ]
    assert len(problems) == len(expected)
    for p, e in zip(problems, expected):
        assert p.startswith(e), (p, e)


def test_process_and_frame_problems(root):
    t = _tapeout(root, GOOD.replace("process: example", "process: fabx"))
    assert t.check()[0].startswith("process: no process 'fabx'")
    assert t.check(process="example") == []               # --process overrides
    (t.path / "dies.py").write_text(DIES.replace('"_usable"', '"_unused"'))
    problems = t.check(process="example")
    assert any("frame dies.py:frame: the frame has no usable area" in p for p in problems)


def test_frame_from_project_module(root):
    (root / "components" / "frames.py").write_text(DIES)
    t = _tapeout(root, GOOD.replace('"dies.py:frame"', '"components.frames:frame"'))
    (t.path / "dies.py").unlink()
    assert t.check() == []
    t2 = _tapeout(root, GOOD.replace('"dies.py:frame"', '"nowhere.py:frame"'), "run 2")
    assert any("frame nowhere.py:frame" in p for p in t2.check())


def test_backend_without_tapeout_functions(root):
    (root / "half.py").write_text("def build(*a, **k): ...\ndef write_gds(*a, **k): ...\n"
                                  "def preview(*a, **k): ...\n")
    toml = root / "simflow.toml"
    toml.write_text(toml.read_text().replace('backend = "stub_tape"', 'backend = "half"'))
    settings.cache_clear()
    with pytest.raises(TypeError, match="lacks anchors, place, footprint, compose, usable_area"):
        _tapeout(root).build()


def test_top_cell_names():
    assert top_cell_name("CQ-T003", "A", {"charset": "A-Za-z0-9_"}) == "CQ_T003_A"
    assert top_cell_name("CQ-T003", "A", {"charset": "A-Za-z0-9_\\-"}) == "CQ-T003_A"
    assert top_cell_name("CQ-T003", "A", None) == "CQ_T003_A"


def test_cli(root, capsys):
    assert main(["tapeout", "new", "cli run"]) == 0
    t = Tapeout.open("T001")
    (t.path / "tapeout.yaml").write_text(GOOD)
    (t.path / "dies.py").write_text(DIES)
    assert main(["tapeout", "check", "1"]) == 0
    assert "CQ-T001: fine" in capsys.readouterr().out
    assert main(["tapeout", "build", "1", "A"]) == 0
    out = capsys.readouterr().out
    assert "top cell CQ_T001_A, 2 placement(s)" in out and " B " not in out
    (t.path / "tapeout.yaml").write_text(BAD)
    assert main(["tapeout", "check", "1"]) == 1
    assert "5 problem(s)" in capsys.readouterr().out
    assert main(["tapeout", "build", "1"]) == 1
    assert main(["list", "--kind", "tapeout"]) == 0
    assert "cli run" in capsys.readouterr().out


# ------------------------------------------------------------------ real ZHK
@pytest.mark.skipif(importlib.util.find_spec("zeroheliumkit") is None,
                    reason="zeroheliumkit not installed")
def test_zhk_template_tapeout(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMFLOW_HOME", str(tmp_path / "home"))
    r = init_project(tmp_path / "Z" / "sim", "Z", "Z-S", register=False)
    monkeypatch.chdir(r)
    try:
        t = new_tapeout(r, "first run")
        assert t.check() == []
        rec = t.build()
        sha = rec["dies"]["A"]["sha256"]
        assert rec["dies"]["A"]["top_cell"] == "Z_T001_A"
        assert rec["dies"]["A"]["size"] == [300.0, 300.0]
        assert t.build()["dies"]["A"]["sha256"] == sha            # byte-identical rebuild
        import gdstk
        (top,) = gdstk.read_gds(str(t.build_dir / "A.gds")).top_level()
        assert top.name == "Z_T001_A"
        assert sorted(c.cell.name for c in top.references) == ["Z_T001_A_frame", "Z_T001_A_t1",
                                                                "Z_T001_A_t2"]
        spec = (t.path / "tapeout.yaml").read_text()
        (t.path / "tapeout.yaml").write_text(spec.replace("at: [200, 150]", "at: [105, 150]"))
        assert any("t1 overlaps t2" in p for p in t.check())
    finally:
        settings.cache_clear()
