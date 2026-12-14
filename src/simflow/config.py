"""Config composition, sweeps, hashing, flattening, run naming."""
from __future__ import annotations

import hashlib
import itertools
import json
import re
from pathlib import Path

from omegaconf import DictConfig, ListConfig, OmegaConf


def to_plain(cfg):
    if isinstance(cfg, (DictConfig, ListConfig)):
        return OmegaConf.to_container(cfg, resolve=True)
    return cfg


def stable_hash(obj, n: int = 10) -> str:
    s = json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha1(s.encode()).hexdigest()[:n]


HASHED_PRIVATE = ("_source",)   # which frozen code a released design reference builds from


def hashed_part(section) -> dict:
    """Top-level keys starting with '_' (e.g. _np, _executable) are execution
    details: stored in config.yaml but never part of any hash. Except `_source` (set by a
    released design reference): it names the frozen code, so the same params built from a
    release and from the live design stay separate runs."""
    return {k: v for k, v in (section or {}).items()
            if not str(k).startswith("_") or k in HASHED_PRIVATE}


def physics_hash(cfg: dict, sections: list[str]) -> str:
    return stable_hash({s: hashed_part(cfg.get(s)) for s in sections})


def compose(root: Path, base: dict, *override_dicts: dict) -> DictConfig:
    """base = {section: path relative to project root}; overrides use dotted keys.
    Sections with `ref:` (a design or a released placement) are resolved last, so a ref
    can be overridden or swept (see refs.py)."""
    cfg = OmegaConf.create({sec: OmegaConf.load(root / path) for sec, path in base.items()})
    for ov in override_dicts:
        for k, v in (ov or {}).items():
            OmegaConf.update(cfg, k, v, force_add=True)
    plain = to_plain(cfg)
    if any(isinstance(v, dict) and "ref" in v for v in plain.values()):
        from .refs import resolve_refs
        cfg = OmegaConf.create(resolve_refs(root, plain))
    return cfg


def expand_sweep(sweep) -> list[dict]:
    """grid: cartesian product. zip: lockstep (equal-length lists)."""
    sweep = to_plain(sweep) or {}
    params = sweep.get("params") or {}
    if not params:
        return [{}]
    names, values = list(params), list(params.values())
    mode = sweep.get("mode", "grid")
    if mode == "grid":
        combos = itertools.product(*values)
    elif mode == "zip":
        if len({len(v) for v in values}) != 1:
            raise ValueError(f"zip sweep needs equal-length lists, got { {k: len(v) for k, v in params.items()} }")
        combos = zip(*values)
    else:
        raise ValueError(f"unknown sweep mode {mode!r}")
    return [dict(zip(names, c)) for c in combos]


def flatten(d: dict, prefix: str = "") -> dict:
    """Nested dict -> {'a.b.c': v}. Lists become JSON strings (keeps table columns scalar)."""
    out = {}
    for k, v in (d or {}).items():
        key = f"{prefix}{k}"
        if isinstance(v, dict):
            out.update(flatten(v, key + "."))
        elif isinstance(v, (list, tuple)):
            out[key] = json.dumps(v, default=str)
        else:
            out[key] = v
    return out


def _fmt(v) -> str:
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v)


def format_run_label(template: str | None, swept: dict, cfg_flat: dict) -> str:
    """'L{geometry.length}_ms{mesh.max_size}' -> 'L2000_ms50'.
    Default: last key component + value of each swept param."""
    if template:   # swept keys first: they may address list entries (mesh.gmsh.fields.Box.0.VIn)
        label = re.sub(r"\{([^{}]+)\}",
                       lambda m: _fmt(swept.get(m.group(1), cfg_flat.get(m.group(1), "NA"))), template)
    elif swept:
        label = "_".join(f"{k.split('.')[-1]}{_fmt(v)}" for k, v in swept.items())
    else:
        label = "base"
    return re.sub(r"[^A-Za-z0-9._-]+", "-", label).strip("-")[:80]
