"""Create projects (`simflow init`) and studies (`simflow new`)."""
from __future__ import annotations

import re
import shutil
import time
from pathlib import Path

from .project import (PKG_DATA, find_study_type, register_project, settings, studies_dir)

TEXT_SUFFIXES = {".md", ".yaml", ".yml", ".ipynb", ".txt", ".py", ".toml", ".edp", ""}


def slugify(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:60]


def _fill(folder: Path, subs: dict) -> None:
    for f in folder.rglob("*"):
        if f.is_file() and f.suffix in TEXT_SUFFIXES:
            try:
                t = f.read_text()
            except UnicodeDecodeError:
                continue
            for k, v in subs.items():
                t = t.replace(k, v)
            f.write_text(t)


# ------------------------------------------------------------------ projects
def init_project(target: Path, name: str, id_prefix: str = "S", register: bool = True) -> Path:
    """Create a project skeleton in `target` (e.g. MyProject/sim). Refuses to overwrite."""
    target = Path(target).resolve()
    if (target / "simflow.toml").exists():
        raise FileExistsError(f"{target} already has simflow.toml")
    target.mkdir(parents=True, exist_ok=True)
    src = PKG_DATA / "project_skeleton"
    for item in src.iterdir():
        dst = target / item.name
        if dst.exists():
            raise FileExistsError(f"{dst} exists; init into an empty folder or remove it")
        (shutil.copytree if item.is_dir() else shutil.copy2)(item, dst)
    _fill(target, {"{{project}}": name, "{{prefix}}": id_prefix,
                   "{{created}}": time.strftime("%Y-%m-%d")})
    settings.cache_clear()
    if register:
        register_project(target)
    return target


# ------------------------------------------------------------------- studies
def next_id(root: Path) -> str:
    s = settings(root)
    pat = re.compile(rf"^{re.escape(s['id_prefix'])}(\d+)_")
    nums = [int(m.group(1)) for d in studies_dir(root).iterdir() if (m := pat.match(d.name))]
    return f"{s['id_prefix']}{(max(nums) + 1 if nums else 1):0{s['id_digits']}d}"


def new_study(root: Path, study_type: str, title: str, tags: list[str] | None = None) -> Path:
    origin, src = find_study_type(root, study_type)
    sid = next_id(root)
    slug = slugify(title)
    folder = studies_dir(root) / f"{sid}_{time.strftime('%Y-%m')}_{slug}"
    shutil.copytree(src, folder)
    _fill(folder, {"{{id}}": sid, "{{title}}": title, "{{type}}": study_type, "{{slug}}": slug,
                   "{{created}}": time.strftime("%Y-%m-%d"), "{{tags}}": ", ".join(tags or []),
                   "{{project}}": settings(root)["name"]})
    for sub in ("derived", "figures", "jobs"):
        (folder / sub).mkdir(exist_ok=True)
        (folder / sub / ".gitkeep").touch()
    runs_root = settings(root)["runs_root"]
    if runs_root:  # big data elsewhere, symlinked in
        target = Path(runs_root).expanduser() / settings(root)["name"] / folder.name
        target.mkdir(parents=True, exist_ok=True)
        (folder / "runs").symlink_to(target, target_is_directory=True)
    else:
        (folder / "runs").mkdir(exist_ok=True)
    return folder
