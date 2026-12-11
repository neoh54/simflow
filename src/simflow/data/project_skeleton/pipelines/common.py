"""Stage functions: (cfg, inputs, out) -> dict of scalars.

Placeholders for your real code (ZHK / gdstk geometry, gmsh meshing, Palace / FreeFEM++).
Anything here that more than one project needs should move into your shared library
(e.g. `zeroheliumkit.sim`) and be imported from there instead, see eigen.py.

Rules of thumb:
  * write ONLY into `out`
  * read upstream files from `inputs["<stage>"]`
  * return small scalars (freqs, Q, energies, n_elements) -> they land in the index
  * big arrays -> files in `out` (zarr, or the solver's native output)
"""
from __future__ import annotations

import json
import math
import shutil
from pathlib import Path

from omegaconf import OmegaConf

from simflow import run_cmd
from simflow.project import find_root


# ----------------------------------------------------------------- geometry
def make_geometry(cfg, inputs, out: Path) -> dict:
    # REAL: build with ZHK / gdstk and export, e.g. lib.write_gds(out / "geometry.gds")
    geom = OmegaConf.to_container(cfg, resolve=True)
    (out / "geometry.json").write_text(json.dumps(geom, indent=2))
    return {"area_um2": cfg.width * cfg.length}


# --------------------------------------------------------------------- mesh
def make_mesh(cfg, inputs, out: Path) -> dict:
    geom_dir = inputs["geometry"]
    # REAL: gmsh.open(geom_dir / "geometry.gds" or .step) ... gmsh.write(str(out / "mesh.msh"))
    geom = json.loads((geom_dir / "geometry.json").read_text())
    n_el = int(geom["width"] * geom["length"] / cfg.max_size ** 2 * 50)
    (out / "mesh.msh").write_text(f"placeholder mesh, {n_el} elements\n")
    return {"n_elements": n_el}


# -------------------------------------------------------------------- solve
def solve(cfg, inputs, out: Path) -> dict:
    engine = cfg.engine
    if engine == "palace":
        return _solve_palace(cfg, inputs, out)
    if engine == "freefem":
        return _solve_freefem(cfg, inputs, out)
    if engine == "dummy":
        return _solve_dummy(cfg, inputs, out)
    raise ValueError(f"unknown engine {engine!r}")


def _solve_palace(cfg, inputs, out: Path) -> dict:
    """cfg.palace mirrors Palace's JSON config 1:1, so any Palace key can be
    swept with a dotted override, e.g.  solver.palace.Solver.Eigenmode.Target: 6.0"""
    pal = OmegaConf.to_container(cfg.palace, resolve=True)
    pal.setdefault("Model", {})["Mesh"] = str(inputs["mesh"] / "mesh.msh")
    pal.setdefault("Problem", {})["Output"] = str(out / "postpro")
    (out / "palace.json").write_text(json.dumps(pal, indent=2))
    cmd = (["mpirun", "-np", str(cfg["_np"])] if cfg["_np"] > 1 else []) + [cfg["_executable"], "palace.json"]
    run_cmd(cmd, cwd=out, log_name="palace.log")
    return _parse_palace_eig(out / "postpro" / "eig.csv")


def _parse_palace_eig(path: Path) -> dict:
    # Palace column names vary slightly between versions -> match loosely; check yours.
    import polars as pl
    df = pl.read_csv(path)
    df = df.rename({c: c.strip() for c in df.columns})
    fcol = next(c for c in df.columns if c.startswith("Re"))
    qcol = next((c for c in df.columns if c.startswith("Q")), None)
    res = {f"f{i}_GHz": float(v) for i, v in enumerate(df[fcol])}
    if qcol:
        res.update({f"Q{i}": float(v) for i, v in enumerate(df[qcol])})
    return res


def _solve_freefem(cfg, inputs, out: Path) -> dict:
    """Script reads params with getARGV("-name", default). Write results as JSON
    to 'summary.json'-compatible file `ff_results.json` from the .edp."""
    script = find_root(out) / cfg.script
    shutil.copy(script, out / script.name)  # snapshot the exact script used
    args = []
    for k, v in OmegaConf.to_container(cfg.args, resolve=True).items():
        args += [f"-{k}", str(v)]
    args += ["-mesh", str(inputs["mesh"] / "mesh.msh")]
    run_cmd([cfg["_executable"], "-nw", script.name, *args], cwd=out, log_name="freefem.log")
    rf = out / "ff_results.json"
    return json.loads(rf.read_text()) if rf.exists() else {}


def _solve_dummy(cfg, inputs, out: Path) -> dict:
    """Fake physics so the template runs without Palace installed."""
    geom = json.loads((inputs["geometry"] / "geometry.json").read_text())
    f0 = 3e5 / (2 * geom["length"] * math.sqrt(cfg.eps_r))  # toy half-wave resonator, GHz (length in um)
    return {"f0_GHz": round(f0, 4), "Q0": round(1e4 / (1 + geom["gap"]), 1)}
