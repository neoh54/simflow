"""Study = one question = one folder.

studies/S012_2026-12_resonator-gap-vs-length/
    README.md        description (YAML front-matter + prose)
    study.yaml       definition: pipeline, base presets, groups, sweeps
    runs/<group>/<rNNN_label>/   one self-contained folder per run
    runs.parquet     generated index
"""
from __future__ import annotations

import importlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import yaml
from omegaconf import DictConfig, OmegaConf

from .config import compose, expand_sweep, flatten, format_run_label, physics_hash, to_plain
from .project import activate, find_root, settings, studies_dir


# ------------------------------------------------------------------ pipeline
@dataclass
class Stage:
    """fn(cfg_section, inputs: {upstream: Path}, out: Path) -> dict of scalars | None

    `fingerprint(cfg_section) -> str`, optional: a hash of inputs the config can't see
    (e.g. the source files of a design builder). It is mixed into the stage key, so
    editing those files recomputes the stage. A "module:function" string is resolved
    after the project is activated. Both fn and fingerprint get the section with `_root`
    (the project root) added; `_` keys are never hashed."""
    name: str
    fn: Callable
    section: str
    upstream: list[str] = field(default_factory=list)
    version: int = 1   # bump when the stage CODE changes in a way that should invalidate results
    fingerprint: Callable | str | None = None

    def fingerprint_fn(self) -> Callable | None:
        if isinstance(self.fingerprint, str):
            mod, _, attr = self.fingerprint.partition(":")
            return getattr(importlib.import_module(mod), attr)
        return self.fingerprint


@dataclass
class Pipeline:
    stages: list[Stage]
    tools: dict[str, list[str]] = field(default_factory=dict)   # name -> version command

    @property
    def sections(self) -> list[str]:
        return list(dict.fromkeys(s.section for s in self.stages))


def load_pipeline(ref: str, root: Path | None = None) -> Pipeline:
    """'pipelines.zhk:ELECTROSTATIC' -> Pipeline object (project code_paths activated first)"""
    if root is not None:
        activate(root)
    mod, _, attr = ref.partition(":")
    return getattr(importlib.import_module(mod), attr)


# --------------------------------------------------------------------- study
def read_frontmatter(readme: Path) -> dict:
    if not readme.exists():
        return {}
    text = readme.read_text()
    if not text.startswith("---"):
        return {}
    _, fm, _ = text.split("---", 2)
    meta = yaml.safe_load(fm) or {}
    return {k: (str(v) if not isinstance(v, (list, int, float, bool, type(None))) else v)
            for k, v in meta.items()}


@dataclass
class Point:
    group: str
    tags: list[str]
    swept: dict
    cfg: DictConfig
    label: str
    config_hash: str


class Study:
    def __init__(self, path: Path):
        self.path = Path(path).resolve()
        if not (self.path / "study.yaml").exists():
            raise FileNotFoundError(f"{self.path} has no study.yaml")
        self.root = find_root(self.path)
        activate(self.root)

    @classmethod
    def open(cls, ref: str | Path = ".") -> "Study":
        """Path to a study folder, '.', or an ID / ID prefix like 'S012'."""
        p = Path(ref)
        if (p / "study.yaml").exists():
            return cls(p)
        root = find_root()
        sdir, prefix = studies_dir(root), settings(root)["id_prefix"]
        hits = []
        for pat in (f"{ref}*", f"{prefix}{ref}*", f"*{ref}_*"):   # 'CQ-S012', 'S012'->'CQ-S012', '012'
            hits = [h for h in sorted(sdir.glob(pat)) if (h / "study.yaml").exists()]
            if hits:
                break
        if len(hits) != 1:
            raise FileNotFoundError(f"study {ref!r}: {len(hits)} matches {[h.name for h in hits]}")
        return cls(hits[0])

    # --- descriptors
    @property
    def name(self) -> str:
        return self.path.name

    @property
    def meta(self) -> dict:
        return read_frontmatter(self.path / "README.md")

    @property
    def definition(self) -> DictConfig:
        return OmegaConf.load(self.path / "study.yaml")

    @property
    def pipeline(self) -> Pipeline:
        return load_pipeline(self.definition.pipeline, self.root)

    @property
    def runs_dir(self) -> Path:
        return self.path / "runs"

    def run_dirs(self) -> list[Path]:
        return sorted(p.parent for p in self.runs_dir.glob("*/*/config.yaml"))

    def run(self, ref: str) -> Path:
        """'r007' or 'r007_L2000' -> run folder"""
        hits = [d for d in self.run_dirs() if d.name.startswith(ref)]
        if len(hits) != 1:
            raise KeyError(f"{ref!r}: {len(hits)} matches")
        return hits[0]

    # --- expansion
    def compose_group(self, group: str | None = None, overrides: dict | None = None) -> DictConfig:
        """Config of a group (no sweep) + extra overrides. Used by prototyping notebooks."""
        d = self.definition
        groups = {g.label: g for g in (d.get("groups") or [])}
        g = groups[group] if group else (next(iter(groups.values())) if groups else {})
        base = {**to_plain(d.base), **to_plain(g.get("base") or {})}
        return compose(self.root, base, to_plain(d.get("overrides") or {}),
                       to_plain(g.get("overrides") or {}), overrides or {})

    def points(self) -> list[Point]:
        d = self.definition
        sections = self.pipeline.sections
        groups = d.get("groups") or [{"label": "A_default", "sweep": d.get("sweep")}]
        pts = []
        for g in groups:
            base = {**to_plain(d.base), **to_plain(g.get("base") or {})}
            for swept in expand_sweep(g.get("sweep")):
                cfg = compose(self.root, base, to_plain(d.get("overrides") or {}),
                              to_plain(g.get("overrides") or {}), swept)
                plain = to_plain(cfg)
                label = format_run_label(g.get("run_name") or d.get("run_name"), swept, flatten(plain))
                pts.append(Point(g.label, list(g.get("tags") or []), swept, cfg, label,
                                 physics_hash(plain, sections)))
        return pts

    # --- results
    def runs(self, refresh: bool = False):
        """Polars DataFrame of all runs (rebuilds runs.parquet if missing or asked)."""
        import polars as pl
        from .index import build_study_index
        f = self.path / "runs.parquet"
        if refresh or not f.exists():
            return build_study_index(self)
        return pl.read_parquet(f)

    def summary(self, run: str) -> dict:
        return json.loads((self.run(run) / "summary.json").read_text())

    def __repr__(self) -> str:
        m = self.meta
        return f"Study({self.name!r}, type={m.get('type')}, status={m.get('status')})"
