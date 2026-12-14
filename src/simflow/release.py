"""Releasing a tapeout, and verifying a release later.

`release(tapeout, note)`:
  1. refuses unless the tapeout is a draft, the project's git tree is clean, every file
     the build uses is tracked by git, and every check of every die passes
  2. writes the **fab package** into <tapeout>/fab/ (a symlink into
     <data_root>/tapeouts/<folder>/fab when data_root is set; never in git), following
     the process's `deliverables`: one GDS per die, a die list, a layer map, previews
  3. freezes the source into <tapeout>/release/source/, laid out like the project
     (simflow.toml, the process file, components/, the used designs, the tapeout), so
     the release can be rebuilt from it alone
  4. writes <tapeout>/release/manifest.yaml (sha256 of every file, placements with
     resolved params and footprints, versions, commits) and release/env.lock
  5. makes the released files read-only and sets `status: released` in the README

Git keeps the proof (release/, in git); data_root keeps the bytes (fab/).

`verify(tapeout, rebuild=False)`: checks every sha256; with rebuild, builds the dies again
from release/source/ and accepts identical bytes, or (when library versions changed) a
backend `diff` of 0 on every layer.
"""
from __future__ import annotations

import csv
import hashlib
import importlib.util
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import yaml

from . import __version__
from .env import git_info, source_commit
from .layout import load_backend
from .project import activate, purge_project_modules, settings
from .records import link_data, set_frontmatter
from .tapeout import Tapeout, TapeoutError, _plain

SKIP_DIRS = {"build", "fab", "release", "__pycache__", ".ipynb_checkpoints", "_trash"}
SKIP_SUFFIXES = {".ipynb", ".pyc"}


class ReleaseError(RuntimeError):
    pass


def _sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _git(root: Path, *args) -> str:
    r = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, timeout=30)
    if r.returncode:
        raise ReleaseError(f"git {' '.join(args)} failed in {root}: {r.stderr.strip()}")
    return r.stdout


def _record_files(folder: Path) -> list[Path]:
    """The source files of a design or tapeout folder: everything except builds, releases,
    notebooks and caches."""
    out = []
    for p in sorted(folder.rglob("*")):
        rel = p.relative_to(folder)
        if p.is_file() and not (set(rel.parts[:-1]) & SKIP_DIRS) and rel.parts[0] not in SKIP_DIRS \
                and p.suffix not in SKIP_SUFFIXES and not p.name.startswith("."):
            out.append(p)
    return out


def _project_module(root: Path, mod: str) -> list[Path]:
    """The file(s) of module `mod` if it lives in the project (a package: its folder)."""
    activate(root)
    try:
        spec = importlib.util.find_spec(mod)
    except ModuleNotFoundError:
        return []
    origin = Path(spec.origin).resolve() if spec and spec.origin else None
    if not origin or not origin.is_relative_to(root.resolve()):
        return []
    if origin.name == "__init__.py":
        return _record_files(origin.parent)
    return [origin]


def source_files(t: Tapeout, dies: dict, proc) -> list[Path]:
    """Every project file a rebuild of this tapeout needs, as absolute paths: settings,
    process, components/, the used designs, frame and backend modules in the project, and
    the tapeout's own files."""
    from .layout import design_settings
    root = t.root
    files = {root / "simflow.toml", proc.path}
    files.update(_record_files(t.path))
    backend = design_settings(root)["backend"].partition(":")[0]
    if backend:
        files.update(_project_module(root, backend))     # a backend kept in the project
    for die in dies.values():
        for p in die.placements.values():
            files.update(_record_files(p.design_path))
        mod = die.frame_builder.rpartition(":")[0]
        if mod and not mod.endswith(".py"):           # "components.frames:frame_std"
            files.update(_project_module(root, mod))
    comp = root / "components"
    if comp.is_dir():
        files.update(_record_files(comp))
    return sorted(Path(os.path.abspath(f)) for f in files)


def _untracked(root: Path, files: list[Path]) -> list[str]:
    rels = [f.relative_to(root).as_posix() for f in files]
    tracked = set(_git(root, "ls-files", "--full-name", "--", *rels).split("\n"))
    prefix = _git(root, "rev-parse", "--show-prefix").strip()
    return [r for r in rels if prefix + r not in tracked]


def env_lock() -> tuple[str, str]:
    """(method, text): `conda list --explicit` of this Python's environment if conda is
    there, else `pip freeze`."""
    conda = os.environ.get("CONDA_EXE") or shutil.which("conda")
    if conda and (Path(sys.prefix) / "conda-meta").is_dir():
        r = subprocess.run([conda, "list", "--explicit", "-p", sys.prefix],
                           capture_output=True, text=True, timeout=120)
        if r.returncode == 0:
            return "conda list --explicit", r.stdout
    r = subprocess.run([sys.executable, "-m", "pip", "freeze"], capture_output=True, text=True,
                       timeout=120)
    return "pip freeze", r.stdout


def _write_csv(path: Path, columns: list[str], rows: list[dict]) -> None:
    with open(path, "w", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(columns)
        for r in rows:
            w.writerow([r[c] for c in columns])


def _read_only(paths) -> None:
    for p in paths:
        p.chmod(p.stat().st_mode & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH))


def _writable(folder: Path) -> None:
    for p in [folder, *folder.rglob("*")]:
        if not p.is_symlink():
            p.chmod(p.stat().st_mode | stat.S_IWUSR)


def preflight(t: Tapeout, require_git: bool = True) -> list[str]:
    """Why `t` can't be released now ([] = it can)."""
    problems = []
    status = t.meta.get("status")
    if status != "draft":
        problems.append(f"{t.id} is {status!r}; only a draft can be released "
                        f"(released tapeouts are immutable: fork it for changes)")
    try:
        proc, built = t.layouts()
    except TapeoutError as e:
        return problems + e.problems
    if require_git:
        g = git_info(t.root)
        if not g["commit"]:
            problems.append(f"{t.root} is not in a git repository with a commit")
        else:
            dirty = _git(t.root, "status", "--porcelain", "--", ".").strip()
            if dirty:
                problems.append("the project's git tree is not clean; commit first:\n      "
                                + "\n      ".join(dirty.splitlines()[:20]))
            _, dies = t.spec()
            missing = _untracked(t.root, source_files(t, dies, proc))
            problems += [f"{m} is not tracked by git" for m in missing]
    return problems


def release(t: Tapeout, note: str = "", require_git: bool = True, lock: bool = True) -> dict:
    """Release a draft tapeout (see the module docstring). Returns the manifest."""
    problems = preflight(t, require_git)
    if problems:
        raise ReleaseError(f"{t.id} can't be released:\n" + "\n".join(f"  - {p}" for p in problems))
    g = git_info(t.root)          # before anything is written
    backend = load_backend(t.root)
    opts, dies = t.spec()
    proc, built = t.layouts(backend=backend)
    s = settings(t.root)
    fields = {"tapeout": t.id, "project": s["name"]}

    # 1. the fab package, written to a temp folder next to fab/ and swapped in
    fab = t.path / "fab"
    if not fab.exists() and not fab.is_symlink():
        link_data(t.root, "tapeout", t.path, "fab")
    fab_real = fab.resolve()
    tmp = fab_real.parent / f".{fab_real.name}.tmp"
    if tmp.exists():
        _writable(tmp)
        shutil.rmtree(tmp)
    tmp.mkdir()
    kw = {"cell_names": proc.cell_names} if proc.cell_names else {}
    die_rows, die_info = [], {}
    for dname, b in built.items():
        gname = proc.deliverable("gds_name").format(die=dname, **fields)
        backend.write_gds(b.layout, tmp / gname, proc.layers, b.top_cell, **kw)
        png = f"{Path(gname).stem}.png"
        backend.preview(b.layout, tmp / png, labels=b.labels)
        sha = _sha256(tmp / gname)
        die_rows.append({"die": dname, "file": gname, "top_cell": b.top_cell,
                         "width_um": b.size[0] if b.size else "", "height_um": b.size[1] if b.size else "",
                         "sha256": sha, "n_placements": len(b.placements)})
        die_info[dname] = {"gds": gname, "preview": png, "top_cell": b.top_cell, "sha256": sha,
                           "size": b.size, "frame": {"builder": dies[dname].frame_builder,
                                                     "params": dies[dname].frame_params},
                           "placements": b.placements}
    dl, lm = proc.deliverable("die_list"), proc.deliverable("layer_map")
    _write_csv(tmp / dl["name"].format(die="", **fields), dl["columns"], die_rows)
    _write_csv(tmp / lm["name"].format(die="", **fields), lm["columns"],
               [{"name": n, "layer": v[0], "datatype": v[1]} for n, v in sorted(proc.layers.items())])
    if any(fab_real.iterdir()):
        _writable(fab_real)
    shutil.rmtree(fab_real)
    tmp.rename(fab_real)
    fab_files = {p.name: _sha256(p) for p in sorted(fab_real.iterdir())}

    # 2. frozen source, laid out like the project
    rel_dir = t.path / "release"
    if rel_dir.exists():
        _writable(rel_dir)
        shutil.rmtree(rel_dir)
    src = rel_dir / "source"
    src_files = {}
    for f in source_files(t, dies, proc):
        rel = f.relative_to(t.root)
        dst = src / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, dst)
        src_files[rel.as_posix()] = _sha256(dst)

    # 3. manifest and environment lock
    method, lock_text = env_lock() if lock else ("none", "")
    if lock:
        (rel_dir / "env.lock").write_text(lock_text)
    manifest = {
        "tapeout": t.id, "title": t.meta.get("title", ""),
        "released": time.strftime("%Y-%m-%dT%H:%M:%S"), "note": note,
        "project": s["name"], "git_commit": g["commit"], "git_dirty": g["dirty"],
        "process": {"name": proc.name, "fab": proc.fab, "sha256": proc.sha256,
                    "file": proc.path.relative_to(t.root).as_posix()},
        "options": {"margin": opts["margin"], "footprint": opts["footprint"]},
        "fab_package": {"folder": "fab", "files": fab_files},
        "env_lock": {"method": method,
                     "sha256": _sha256(rel_dir / "env.lock") if lock else None},
        "versions": {"simflow": __version__, **{k: v for k, v in _plain(
            getattr(backend, "versions", dict)()).items()}},
        "source_commits": {p: source_commit(p) for p in ("simflow", "zeroheliumkit")
                           if importlib.util.find_spec(p)},
        "dies": die_info,
        "source": src_files,
    }
    (rel_dir / "manifest.yaml").write_text(yaml.safe_dump(_plain(manifest), sort_keys=False))

    # 4. read-only, status
    _read_only([p for p in fab_real.iterdir()])
    _read_only([p for p in rel_dir.rglob("*") if p.is_file()])
    set_frontmatter(t.path / "README.md", status="released",
                    released=time.strftime("%Y-%m-%d"), release_note=note or None)
    return manifest


# ----------------------------------------------------------------------- verify
def manifest(t: Tapeout) -> dict:
    f = t.path / "release" / "manifest.yaml"
    if not f.exists():
        raise ReleaseError(f"{t.id} has no release (no {f.relative_to(t.root)})")
    return yaml.safe_load(f.read_text())


def verify(t: Tapeout, rebuild: bool = False) -> dict:
    """{'ok': bool, 'problems': [...], 'notes': [...]} for a released tapeout."""
    m = manifest(t)
    problems, notes = [], []
    fab = t.path / "fab"
    for name, sha in m["fab_package"]["files"].items():
        p = fab / name
        if not p.exists():
            problems.append(f"fab/{name} is missing (is data_root mounted? {fab.resolve()})")
        elif _sha256(p) != sha:
            problems.append(f"fab/{name}: sha256 differs from the manifest")
    src = t.path / "release" / "source"
    for rel, sha in m["source"].items():
        p = src / rel
        if not p.exists():
            problems.append(f"release/source/{rel} is missing")
        elif _sha256(p) != sha:
            problems.append(f"release/source/{rel}: sha256 differs from the manifest")
        live = t.root / rel
        if Path(rel).name == "README.md":
            continue                        # documentation; the release itself updates it
        if not live.exists():
            notes.append(f"{rel} no longer exists in the project (the release keeps its copy)")
        elif p.exists() and _sha256(live) != sha:
            notes.append(f"{rel} changed since the release (the release keeps its copy)")
    lock = t.path / "release" / "env.lock"
    if m.get("env_lock", {}).get("sha256") and (not lock.exists() or _sha256(lock) != m["env_lock"]["sha256"]):
        problems.append("release/env.lock is missing or differs from the manifest")
    if rebuild and not problems:
        problems += _rebuild(t, m, notes)
    return {"ok": not problems, "problems": problems, "notes": notes}


def _rebuild(t: Tapeout, m: dict, notes: list[str]) -> list[str]:
    """Build every die again from release/source/ and compare with the released GDS."""
    src_root = t.path / "release" / "source"
    rel = t.path.relative_to(t.root)
    frozen = Tapeout(src_root / rel)
    problems = []
    purge_project_modules(t.root)     # the frozen designs must import the frozen components/
    try:
        backend = load_backend(src_root)
        proc, built = frozen.layouts(backend=backend)
        versions = _plain(getattr(backend, "versions", dict)())
        with tempfile.TemporaryDirectory() as d:
            for dname, info in m["dies"].items():
                if dname not in built:
                    problems.append(f"rebuild: die {dname} is missing from the frozen source")
                    continue
                out = Path(d) / info["gds"]
                kw = {"cell_names": proc.cell_names} if proc.cell_names else {}
                backend.write_gds(built[dname].layout, out, proc.layers, built[dname].top_cell, **kw)
                if _sha256(out) == info["sha256"]:
                    continue
                released = t.path / "fab" / info["gds"]
                differ = {k: v for k, v in (m.get("versions") or {}).items()
                          if k != "simflow" and versions.get(k) != v}
                diff = getattr(backend, "diff", None)
                if callable(diff):
                    areas = diff(released, out, None)
                    bad = {k: v for k, v in areas.items() if v}
                    if not bad:
                        notes.append(f"rebuild: {info['gds']} has different bytes but the same "
                                     f"geometry (versions now: {differ or 'unchanged'})")
                        continue
                    problems.append(f"rebuild: {info['gds']} differs: XOR area per layer {bad} "
                                    f"(versions changed: {differ or 'none'})")
                else:
                    problems.append(f"rebuild: {info['gds']} has different bytes, and the "
                                    f"backend has no diff (versions changed: {differ or 'none'})")
    except (TapeoutError, ValueError, TypeError) as e:
        problems.append(f"rebuild from release/source failed: {e}")
    finally:
        activate(t.root)          # back to the real project's code
    return problems


# ------------------------------------------------------------- reverse index
def used_by(root: Path, design_id: str) -> list[dict]:
    """Released placements of a design, from every tapeout's manifest:
    [{tapeout, die, placement, ref, variant, params}]."""
    from .records import record_dirs
    out = []
    for d in record_dirs(root, "tapeout"):
        f = d / "release" / "manifest.yaml"
        if not f.exists():
            continue
        m = yaml.safe_load(f.read_text())
        for die, info in (m.get("dies") or {}).items():
            for name, p in (info.get("placements") or {}).items():
                if p.get("design") == design_id:
                    out.append({"tapeout": m["tapeout"], "die": die, "placement": name,
                                "ref": f"{m['tapeout']}-{die}/{name}", "variant": p.get("variant"),
                                "params": p.get("params")})
    return out


__all__ = ["ReleaseError", "env_lock", "manifest", "preflight", "release", "used_by", "verify"]
