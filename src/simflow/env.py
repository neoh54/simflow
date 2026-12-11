"""Provenance: git state, solver/tool versions, Python package versions."""
from __future__ import annotations

import importlib.util
import os
import platform
import shutil
import socket
import subprocess
import time
from functools import lru_cache
from importlib import metadata
from pathlib import Path


def _run(cmd: list[str], cwd=None, timeout=10) -> str:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=cwd)
        return (r.stdout or r.stderr).strip()
    except Exception as e:  # noqa: BLE001
        return f"error: {e}"


def git_info(root: Path) -> dict:
    commit = _run(["git", "rev-parse", "HEAD"], cwd=root)
    if not commit or commit.startswith(("error", "fatal")):
        return {"commit": None, "dirty": None}
    return {"commit": commit, "dirty": bool(_run(["git", "status", "--porcelain"], cwd=root))}


@lru_cache
def _tool_version(cmd: tuple[str, ...]) -> str:
    if not shutil.which(cmd[0]):
        return "not found"
    out = _run(list(cmd))
    return out.splitlines()[0][:120] if out else "unknown"


def tool_versions(tools: dict[str, list[str]]) -> dict:
    return {name: _tool_version(tuple(cmd)) for name, cmd in (tools or {}).items()}


def package_versions(names=("simflow", "omegaconf", "polars", "numpy",
                            "gmsh", "gdstk", "zeroheliumkit", "zarr")) -> dict:
    out = {}
    for n in names:
        try:
            out[n] = metadata.version(n)
        except metadata.PackageNotFoundError:
            pass
    return out


@lru_cache
def source_commit(package: str) -> dict | None:
    """Git commit of a package's source tree (meaningful for editable installs,
    where the version number doesn't change between commits)."""
    spec = importlib.util.find_spec(package)
    if spec is None or not spec.origin:
        return None
    pkg_dir = Path(spec.origin).parent
    commit = _run(["git", "rev-parse", "HEAD"], cwd=pkg_dir)
    if not commit or commit.startswith(("error", "fatal")):
        return None
    return {"commit": commit, "dirty": bool(_run(["git", "status", "--porcelain", "."], cwd=pkg_dir))}


def snapshot(root: Path, tools: dict, source_packages=("simflow", "zeroheliumkit")) -> dict:
    return {
        "conda_env": os.environ.get("CONDA_DEFAULT_ENV"),
        "time": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "host": socket.gethostname(),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "git": git_info(root),
        "tools": tool_versions(tools),
        "packages": package_versions(),
        "sources": {p: c for p in source_packages if (c := source_commit(p))},
    }


def append_environment_txt(study_dir: Path, snap: dict) -> None:
    lines = [f"## {snap['time']}  host={snap['host']}  python={snap['python']}  "
             f"conda_env={snap.get('conda_env')}",
             f"project git: {snap['git']['commit']}  dirty={snap['git']['dirty']}",
             *[f"source {k}: {v['commit']}  dirty={v['dirty']}" for k, v in snap.get("sources", {}).items()],
             *[f"tool {k}: {v}" for k, v in snap["tools"].items()],
             *[f"pkg  {k}=={v}" for k, v in snap["packages"].items()], ""]
    with open(study_dir / "environment.txt", "a") as f:
        f.write("\n".join(lines) + "\n")


def run_cmd_logged(cmd: list, cwd: Path, log_name: str = "solver.log", env: dict | None = None) -> None:
    """Run an external program (palace, FreeFem++, gmsh ...) in `cwd`, log stdout+stderr
    to a file there, raise on non-zero exit."""
    cwd = Path(cwd)
    with open(cwd / log_name, "w") as log:
        log.write("$ " + " ".join(map(str, cmd)) + "\n\n")
        log.flush()
        proc = subprocess.run(list(map(str, cmd)), cwd=cwd, stdout=log,
                              stderr=subprocess.STDOUT, env=env)
    if proc.returncode != 0:
        raise RuntimeError(f"{cmd[0]} exited with {proc.returncode}; see {log_name}")
