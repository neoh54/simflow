"""A toy pipeline with fake physics: runs anywhere, in a second, with no solver installed.

For learning simflow, for the `toy_sweep` study type and for tests. Real studies use
pipelines.zhk. Stage functions follow the same rules as real ones:

  * write ONLY into `out`
  * read upstream files from `inputs["<stage>"]`
  * return small scalars (they land in the results table); big data goes to files
"""
from __future__ import annotations

import json
import math
from pathlib import Path

from simflow import Pipeline, Stage


def _plain(cfg) -> dict:
    return {k: v for k, v in dict(cfg).items() if not str(k).startswith("_")}


def geometry(cfg, inputs, out: Path) -> dict:
    (out / "geometry.json").write_text(json.dumps(_plain(cfg), indent=2))
    return {"area_um2": cfg.width * cfg.length}


def mesh(cfg, inputs, out: Path) -> dict:
    geom = json.loads((inputs["geometry"] / "geometry.json").read_text())
    n_el = int(geom["width"] * geom["length"] / cfg.max_size ** 2 * 50)
    (out / "mesh.json").write_text(json.dumps({"n_elements": n_el}))
    return {"n_elements": n_el}


def solve(cfg, inputs, out: Path) -> dict:
    geom = json.loads((inputs["geometry"] / "geometry.json").read_text())
    f0 = 3e5 / (2 * geom["length"] * math.sqrt(cfg.eps_r))   # half-wave resonator, GHz (um)
    return {"f0_GHz": round(f0, 4), "Q0": round(1e4 / (1 + geom["gap"]), 1)}


TOY = Pipeline(stages=[
    Stage("geometry", geometry, section="geometry"),
    Stage("mesh", mesh, section="mesh", upstream=["geometry"]),
    Stage("solve", solve, section="solver", upstream=["mesh", "geometry"]),
])
