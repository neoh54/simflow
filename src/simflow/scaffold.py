"""Create projects (`simflow init`) and studies (`simflow new`)."""
from __future__ import annotations

import shutil
import time
from pathlib import Path

from .project import PKG_DATA, find_study_type, register_project, settings
from .records import fill, link_data, new_record, next_id, slugify  # noqa: F401  (re-exported)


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
    fill(target, {"{{project}}": name, "{{prefix}}": id_prefix,
                  "{{created}}": time.strftime("%Y-%m-%d")})
    settings.cache_clear()
    # the example design becomes design record 001; presets refer to its folder
    example = target / "designs" / "_example_trap"
    if example.is_dir():
        folder = new_record(target, "design", example, "example trap")
        shutil.rmtree(example)
        fill(target / "templates", {"{{example_design}}": folder.relative_to(target).as_posix(),
                                    "{{example_design_id}}": folder.name.split("_")[0]})
    if register:
        register_project(target)
    return target


# ------------------------------------------------------------------- studies
def new_study(root: Path, study_type: str, title: str, tags: list[str] | None = None) -> Path:
    origin, src = find_study_type(root, study_type)
    folder = new_record(root, "study", src, title,
                        {"{{type}}": study_type, "{{tags}}": ", ".join(tags or [])})
    for sub in ("derived", "figures", "jobs"):
        (folder / sub).mkdir(exist_ok=True)
        (folder / sub / ".gitkeep").touch()
    link_data(root, "study", folder, "runs", legacy_runs=True)  # big data elsewhere, symlinked in
    return folder
