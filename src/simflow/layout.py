"""Layout backend and process files: what designs and tapeouts need, without geometry code.

simflow never imports a layout library. It calls a **backend** named in simflow.toml:

    [designs]
    backend = "zeroheliumkit.sim:layout_backend"   # a module or object with these functions
    default_process = "example"                     # assets/processes/example.yaml

Backend functions used so far (more come with tapeouts):

    build(builder, params, root=...) -> layout      builder: "path/design.py:build"
    write_gds(layout, path, layer_map, top_cell, cell_names=None)
    preview(layout, path, labels=None)
    check(layout, layer_map, rules) -> [violation]  optional
    versions() -> {name: version}                   optional

A **process** (assets/processes/<name>.yaml) describes one fab's process: logical layer
name -> GDS (layer, datatype), light rules, and what the fab wants delivered. Designs use
logical layer names only; GDS numbers come from the process when a GDS is written.
"""
from __future__ import annotations

import hashlib
import importlib
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .project import activate, settings

REQUIRED = ("build", "write_gds", "preview")
OPTIONAL = ("check", "versions")
RULES = ("min_feature", "min_spacing")
DIE_LIST_COLUMNS = ("die", "file", "top_cell", "width_um", "height_um", "sha256", "n_placements")
LAYER_MAP_COLUMNS = ("name", "layer", "datatype")
DELIVERABLE_DEFAULTS = {
    "gds_name": "{tapeout}_{die}.gds",
    "top_cell": "{tapeout}_{die}",
    "die_list": {"name": "{tapeout}_dies.csv",
                 "columns": ["die", "file", "top_cell", "width_um", "height_um", "sha256"]},
    "layer_map": {"name": "{tapeout}_layers.csv", "columns": ["name", "layer", "datatype"]},
}
NAME_FIELDS = ("tapeout", "die", "project")


# -------------------------------------------------------------------- backend
def design_settings(root: Path) -> dict:
    d = dict(settings(root).get("designs") or {})
    d.setdefault("backend", "")
    d.setdefault("default_process", "")
    return d


def load_backend(root: Path, ref: str | None = None):
    """The layout backend named by `ref` or by [designs] backend. Project code is on
    sys.path first, so a backend can also live in the project."""
    ref = ref or design_settings(root)["backend"]
    if not ref:
        raise ValueError(f"{root / 'simflow.toml'}: no layout backend; add\n"
                         f'[designs]\nbackend = "zeroheliumkit.sim:layout_backend"')
    activate(root)
    mod, _, attr = ref.partition(":")
    obj = importlib.import_module(mod)
    for part in filter(None, attr.split(".")):
        obj = getattr(obj, part)
    missing = [f for f in REQUIRED if not callable(getattr(obj, f, None))]
    if missing:
        raise TypeError(f"layout backend {ref!r} lacks {', '.join(missing)} "
                        f"(needs {', '.join(REQUIRED)})")
    return obj


def backend_versions(backend) -> dict:
    fn = getattr(backend, "versions", None)
    return dict(fn()) if callable(fn) else {}


# -------------------------------------------------------------------- process
class ProcessError(ValueError):
    pass


@dataclass
class Process:
    name: str
    path: Path
    layers: dict[str, tuple[int, int]]
    fab: str = ""
    rules: dict[str, dict[str, float]] = field(default_factory=dict)
    deliverables: dict = field(default_factory=dict)
    sha256: str = ""

    @property
    def cell_names(self) -> dict | None:
        """The fab's cell-name policy {charset, max_len}, or None."""
        return self.deliverables.get("cell_names")

    def deliverable(self, key: str):
        """A deliverables entry with defaults filled in (gds_name, top_cell, die_list,
        layer_map)."""
        default = DELIVERABLE_DEFAULTS[key]
        given = self.deliverables.get(key)
        if isinstance(default, dict):
            return {**default, **(given or {})}
        return given or default


def processes_dir(root: Path) -> Path:
    return root / "assets" / "processes"


def process_names(root: Path) -> list[str]:
    d = processes_dir(root)
    return sorted(p.stem for p in d.glob("*.yaml")) if d.is_dir() else []


def load_process(root: Path, name: str | None = None) -> Process:
    """assets/processes/<name>.yaml, validated; name defaults to [designs] default_process.
    Errors name the file and the key."""
    name = name or design_settings(root)["default_process"]
    if not name:
        raise ProcessError(f"{root / 'simflow.toml'}: no process given and no "
                           f"[designs] default_process; processes: {process_names(root)}")
    f = processes_dir(root) / f"{name}.yaml"
    if not f.exists():
        raise ProcessError(f"no process {name!r}: {f} doesn't exist; "
                           f"processes: {process_names(root)}")
    raw = f.read_bytes()
    try:
        data = yaml.safe_load(raw) or {}
    except yaml.YAMLError as e:
        raise ProcessError(f"{f}: not valid YAML: {e}") from None

    def err(key, msg):
        return ProcessError(f"{f}: {key}: {msg}")

    if not isinstance(data, dict):
        raise err("(top)", "expected a mapping")
    unknown = set(data) - {"name", "fab", "layers", "rules", "deliverables", "notes"}
    if unknown:
        raise err(", ".join(sorted(unknown)), "unknown key(s); allowed: name, fab, layers, "
                                              "rules, deliverables, notes")
    if data.get("name", name) != name:
        raise err("name", f"{data['name']!r} doesn't match the file name {name!r}")

    layers = data.get("layers")
    if not isinstance(layers, dict) or not layers:
        raise err("layers", "expected a mapping of layer name -> [layer, datatype]")
    lm = {}
    for lname, v in layers.items():
        if not (isinstance(v, (list, tuple)) and len(v) == 2
                and all(isinstance(i, int) and not isinstance(i, bool) and 0 <= i <= 65535
                        for i in v)):
            raise err(f"layers.{lname}", f"expected [layer, datatype], integers 0-65535; got {v!r}")
        lm[str(lname)] = (v[0], v[1])

    rules = data.get("rules") or {}
    if not isinstance(rules, dict):
        raise err("rules", "expected a mapping")
    for rule, per_layer in rules.items():
        if rule not in RULES:
            raise err(f"rules.{rule}", f"unknown rule; known: {', '.join(RULES)}")
        if not isinstance(per_layer, dict):
            raise err(f"rules.{rule}", "expected a mapping of layer -> value (um)")
        for lname, v in per_layer.items():
            if lname not in lm:
                raise err(f"rules.{rule}.{lname}", f"layer not in layers ({', '.join(lm)})")
            if isinstance(v, bool) or not isinstance(v, (int, float)) or v <= 0:
                raise err(f"rules.{rule}.{lname}", f"expected a positive number, got {v!r}")

    deliv = data.get("deliverables") or {}
    if not isinstance(deliv, dict):
        raise err("deliverables", "expected a mapping")
    cn = deliv.get("cell_names")
    if cn is not None:
        if not isinstance(cn, dict) or set(cn) - {"charset", "max_len"}:
            raise err("deliverables.cell_names", "expected {charset: ..., max_len: ...}")
        if "charset" in cn:
            try:
                re.compile(f"[{cn['charset']}]")
            except (re.error, TypeError):
                raise err("deliverables.cell_names.charset",
                          f"not a character set like 'A-Za-z0-9_': {cn['charset']!r}") from None
        ml = cn.get("max_len")
        if ml is not None and (isinstance(ml, bool) or not isinstance(ml, int) or ml <= 0):
            raise err("deliverables.cell_names.max_len", f"expected a positive integer, got {ml!r}")

    for key in ("gds_name", "top_cell"):
        v = deliv.get(key)
        if v is not None:
            _check_template(v, f"deliverables.{key}", err)
    for key, allowed in (("die_list", DIE_LIST_COLUMNS), ("layer_map", LAYER_MAP_COLUMNS)):
        v = deliv.get(key)
        if v is None:
            continue
        if not isinstance(v, dict) or set(v) - {"name", "columns", "format"}:
            raise err(f"deliverables.{key}", "expected {name: ..., columns: [...]}")
        if v.get("format", "csv") != "csv":
            raise err(f"deliverables.{key}.format", f"only csv is supported, got {v['format']!r}")
        if "name" in v:
            _check_template(v["name"], f"deliverables.{key}.name", err)
        cols = v.get("columns")
        if cols is not None and (not isinstance(cols, list) or not cols
                                 or set(cols) - set(allowed)):
            raise err(f"deliverables.{key}.columns", f"choose from {', '.join(allowed)}; got {cols!r}")
    unknown = set(deliv) - {"cell_names", "gds_name", "top_cell", "die_list", "layer_map"}
    if unknown:
        raise err("deliverables", f"unknown key(s) {sorted(unknown)}; allowed: cell_names, "
                                  f"gds_name, top_cell, die_list, layer_map")

    return Process(name=name, path=f, layers=lm, fab=str(data.get("fab") or ""),
                   rules={k: dict(v) for k, v in rules.items()}, deliverables=dict(deliv),
                   sha256=hashlib.sha256(raw).hexdigest())


def _check_template(v, key, err) -> None:
    if not isinstance(v, str) or not v:
        raise err(key, f"expected a name template like '{{tapeout}}_{{die}}', got {v!r}")
    try:
        v.format(**{k: "x" for k in NAME_FIELDS})
    except (KeyError, IndexError, ValueError):
        raise err(key, f"{v!r}: only {{{'}, {'.join(NAME_FIELDS)}}} can be filled in") from None


def cell_name(text: str) -> str:
    """A GDS cell name from an ID and variant: anything but letters, digits and _ -> _."""
    return re.sub(r"[^A-Za-z0-9_]", "_", text)
