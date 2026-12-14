"""Projects: discovery (simflow.toml), activation of project code, user config, registry.

A *project* is any folder containing simflow.toml (e.g. MyProject/sim/). It is never
installed: when simflow finds it, the folders in `code_paths` are put on sys.path so
study.yaml can say `pipeline: pipelines.zhk:ELECTROSTATIC`.
"""
from __future__ import annotations

import importlib
import os
import sys
import tomllib
import warnings
from functools import lru_cache
from pathlib import Path

PKG_DATA = Path(__file__).parent / "data"


# ------------------------------------------------------------------- project
def find_root(start: str | Path | None = None) -> Path:
    p = Path(start or Path.cwd()).resolve()
    for d in [p, *p.parents]:
        if (d / "simflow.toml").exists():
            return d
    raise FileNotFoundError(f"no simflow.toml in {p} or its parents (create one with `simflow init`)")


@lru_cache
def settings(root: Path) -> dict:
    s = tomllib.loads((root / "simflow.toml").read_text())
    s.setdefault("name", root.parent.name if root.name in ("sim", "simulations") else root.name)
    s.setdefault("studies_dir", "studies")
    s.setdefault("templates_dir", "templates")
    s.setdefault("id_prefix", "S")
    s.setdefault("id_digits", 3)
    s.setdefault("code_paths", ["."])
    s.setdefault("requires", "")
    s.setdefault("runs_root", "")
    s.setdefault("slurm", {})
    return s


def studies_dir(root: Path) -> Path:
    return root / settings(root)["studies_dir"]


def templates_dir(root: Path) -> Path:
    return root / settings(root)["templates_dir"]


_CHECKED: set[Path] = set()
_CURRENT: Path | None = None


def _code_paths(root: Path) -> list[Path]:
    return [(root / cp).resolve() for cp in settings(root)["code_paths"]]


def purge_project_modules(root: Path) -> list[str]:
    """Forget modules imported from the project's code_paths (pipelines, components,
    designs), so the next import reads the files again. Without this, a long-lived process
    (a notebook kernel) keeps running edited code in its old version while fingerprints,
    computed from the files, already see the new one. Installed packages and simflow
    itself are never purged. Returns the purged module names."""
    paths = [str(p) for p in _code_paths(Path(root).resolve())]
    purged = []
    for name, mod in list(sys.modules.items()):
        f = getattr(mod, "__file__", None) or ""
        if (not f or name == "simflow" or name.startswith("simflow.")
                or "site-packages" in f or "dist-packages" in f):
            continue
        f = os.path.abspath(f)
        if any(f.startswith(p + os.sep) for p in paths):
            del sys.modules[name]
            purged.append(name)
    importlib.invalidate_caches()   # files may have changed within the same mtime tick
    return purged


def activate(root: Path) -> None:
    """Make `root` the current project: its code_paths go first on sys.path, and modules
    imported from another project's code (e.g. its own `pipelines`) are unloaded, so two
    projects can be used in one Python session (notebook, tests). Checks `requires` once."""
    global _CURRENT
    root = Path(root).resolve()
    if root == _CURRENT:
        return
    if _CURRENT is not None:
        for p in map(str, _code_paths(_CURRENT)):
            while p in sys.path:
                sys.path.remove(p)
        purge_project_modules(_CURRENT)
    for p in reversed(_code_paths(root)):
        sp = str(p)
        while sp in sys.path:
            sys.path.remove(sp)
        sys.path.insert(0, sp)
    _CURRENT = root
    if root not in _CHECKED and settings(root)["requires"]:
        _check_requires(settings(root)["requires"], root)
    _CHECKED.add(root)


def _check_requires(spec: str, root: Path) -> None:
    from . import __version__
    try:
        from packaging.specifiers import SpecifierSet
    except ImportError:
        return
    req = spec.removeprefix("simflow").strip()
    if req and __version__ not in SpecifierSet(req):
        warnings.warn(f"project {root} requires simflow{req}, installed is {__version__}",
                      stacklevel=3)


# -------------------------------------------------------------- user config
def user_dir() -> Path:
    """~/.config/simflow (override with SIMFLOW_HOME). Personal study types + project list."""
    return Path(os.environ.get("SIMFLOW_HOME", Path.home() / ".config" / "simflow"))


def study_type_dirs(root: Path | None) -> list[tuple[str, Path]]:
    """Lookup chain, first match wins: project -> user -> built-in."""
    chain = []
    if root is not None:
        chain.append(("project", templates_dir(root) / "study_types"))
    chain.append(("user", user_dir() / "study_types"))
    chain.append(("built-in", PKG_DATA / "study_types"))
    return chain


def find_study_type(root: Path | None, name: str) -> tuple[str, Path]:
    for origin, d in study_type_dirs(root):
        if (d / name / "study.yaml").exists():
            return origin, d / name
    raise ValueError(f"unknown study type {name!r}; available: {[n for n, _ in list_study_types(root)]}")


def list_study_types(root: Path | None) -> list[tuple[str, str]]:
    seen: dict[str, str] = {}
    for origin, d in study_type_dirs(root):
        if d.is_dir():
            for t in sorted(d.iterdir()):
                if (t / "study.yaml").exists():
                    seen.setdefault(t.name, origin)
    return sorted(seen.items())


# ------------------------------------------------------------------ registry
def _registry_file() -> Path:
    return user_dir() / "projects.toml"


def registered_projects() -> dict[str, Path]:
    f = _registry_file()
    if not f.exists():
        return {}
    data = tomllib.loads(f.read_text()).get("projects", {})
    return {k: Path(v) for k, v in data.items()}


def register_project(root: Path) -> str:
    root = Path(root).resolve()
    name = settings(root)["name"]
    projects = registered_projects()
    projects[name] = root
    f = _registry_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    lines = ["# Projects known to simflow (`simflow projects`, `simflow list --all`)", "[projects]"]
    lines += [f'"{k}" = "{v.as_posix()}"' for k, v in sorted(projects.items())]
    f.write_text("\n".join(lines) + "\n")
    return name
