"""Design records: a parametric chip design, its named variants, and its builds.

    designs/CQ-D007_2026-12_charge-qubit-v3/
    ├── README.md        front-matter (id, title, status, parent, ...) + notes
    ├── design.py        build(**params) -> layout   (pure; the source of truth)
    ├── variants.yaml    named parameter sets; `base:` inherits another variant
    ├── design.ipynb     iteration; uses design.py
    └── build/           <variant>.gds, <variant>.png, build.yaml   (regenerable, not in git;
                         a symlink into <data_root>/designs/<folder>/build if data_root is set)

Geometry goes through the project's layout backend (see layout.py); simflow keeps the
records, IDs and files.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import time
from pathlib import Path

import yaml

from .layout import Process, backend_versions, cell_name, load_backend, load_process
from .project import PKG_DATA, purge_project_modules, templates_dir, user_dir
from .records import Record, find_record, link_data, new_record

VARIANT_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")
STATUSES = ("draft", "active", "obsolete", "abandoned")


class VariantError(ValueError):
    pass


def _merge(a: dict, b: dict) -> dict:
    out = dict(a)
    for k, v in b.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def resolve_variants(raw: dict, source: str = "variants.yaml") -> dict[str, dict]:
    """{name: {base: other, **params}} -> {name: params}, `base` chains merged (nested dicts
    merged key by key, the variant's own values win). Cycles and unknown bases are errors."""
    if not isinstance(raw, dict) or not raw:
        raise VariantError(f"{source}: expected a mapping of variant name -> parameters")
    for name, v in raw.items():
        if not VARIANT_NAME.match(str(name)):
            raise VariantError(f"{source}: variant name {name!r}: use letters, digits, _ . -")
        if v is not None and not isinstance(v, dict):
            raise VariantError(f"{source}: {name}: expected a mapping of parameters, got {v!r}")
    done: dict[str, dict] = {}

    def resolve(name, chain):
        if name in done:
            return done[name]
        if name in chain:
            raise VariantError(f"{source}: `base` cycle: {' -> '.join(chain + [name])}")
        v = dict(raw[name] or {})
        base = v.pop("base", None)
        if base is not None:
            if base not in raw:
                raise VariantError(f"{source}: {name}: base {base!r} is not a variant "
                                   f"({', '.join(map(str, raw))})")
            v = _merge(resolve(base, chain + [name]), v)
        done[name] = v
        return v

    return {str(n): resolve(n, []) for n in raw}


def _sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


class Design(Record):
    kind = "design"

    @property
    def builder(self) -> str:
        """'designs/<folder>/design.py:build', relative to the project root."""
        rel = (self.path / "design.py").relative_to(self.root).as_posix()
        return f"{rel}:build"

    def variants(self) -> dict[str, dict]:
        f = self.path / "variants.yaml"
        if not f.exists():
            return {"default": {}}
        try:
            raw = yaml.safe_load(f.read_text())
        except yaml.YAMLError as e:
            raise VariantError(f"{f}: not valid YAML: {e}") from None
        return resolve_variants(raw, str(f))

    def params(self, variant: str = "default") -> dict:
        vs = self.variants()
        if variant not in vs:
            raise VariantError(f"{self.id} has no variant {variant!r}; variants: {', '.join(vs)}")
        return vs[variant]

    @property
    def build_dir(self) -> Path:
        return self.path / "build"

    def layout(self, variant: str = "default", backend=None):
        """The built layout of a variant (opaque; pass it back to the backend)."""
        backend = backend or load_backend(self.root)
        purge_project_modules(self.root)    # pick up edits to design.py and components/
        return backend.build(self.builder, self.params(variant), root=self.root)

    def build(self, variants: list[str] | None = None, process: str | Process | None = None,
              preview: bool = True) -> dict:
        """Build variants (default: all) into build/: <variant>.gds with the process's layer
        map (default: [designs] default_process), <variant>.png, and build.yaml (params,
        sha256, process, backend versions, rule violations). Returns build.yaml's content."""
        backend = load_backend(self.root)
        proc = process if isinstance(process, Process) else load_process(self.root, process)
        all_vs = self.variants()
        names = list(variants or all_vs)
        unknown = [v for v in names if v not in all_vs]
        if unknown:
            raise VariantError(f"{self.id} has no variant(s) {unknown}; variants: {', '.join(all_vs)}")
        out = self.build_dir
        if not out.exists():
            link_data(self.root, "design", self.path, "build")
        record_file = out / "build.yaml"
        record = (yaml.safe_load(record_file.read_text()) or {}) if record_file.exists() else {}
        record.update(design=self.id, process={"name": proc.name, "sha256": proc.sha256},
                      versions=backend_versions(backend))
        record.setdefault("variants", {})
        purge_project_modules(self.root)
        for v in names:
            layout = backend.build(self.builder, all_vs[v], root=self.root)
            top = cell_name(f"{self.id}_{v}")
            gds, tmp = out / f"{v}.gds", out / f".{v}.gds.tmp"
            tmp.unlink(missing_ok=True)
            kw = {"cell_names": proc.cell_names} if proc.cell_names else {}
            backend.write_gds(layout, tmp, proc.layers, top, **kw)
            os.replace(tmp, gds)
            entry = {"params": all_vs[v], "gds": gds.name, "top_cell": top,
                     "sha256": _sha256(gds), "built": time.strftime("%Y-%m-%dT%H:%M:%S")}
            if preview:
                png, tmp = out / f"{v}.png", out / f".{v}.png.tmp.png"
                tmp.unlink(missing_ok=True)
                backend.preview(layout, tmp)
                os.replace(tmp, png)
                entry["preview"] = png.name
            check = getattr(backend, "check", None)
            if callable(check) and proc.rules:
                entry["violations"] = [_plain(x) for x in check(layout, proc.layers, proc.rules)]
            record["variants"][v] = entry
        record["variants"] = dict(sorted(record["variants"].items()))
        record_file.write_text(yaml.safe_dump(record, sort_keys=False))
        return record


def _plain(x):
    """YAML-safe copy of a backend value (tuples, numpy numbers -> lists, floats)."""
    if isinstance(x, dict):
        return {str(k): _plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_plain(v) for v in x]
    if hasattr(x, "item"):
        return x.item()
    return x


# ---------------------------------------------------------------- new / fork
def design_template(root: Path) -> Path:
    """The design record template: project > user > built-in."""
    for d in (templates_dir(root) / "record_types" / "design",
              user_dir() / "record_types" / "design",
              PKG_DATA / "record_types" / "design"):
        if (d / "design.py").exists():
            return d
    raise FileNotFoundError("no design template")   # pragma: no cover


def new_design(root: Path, title: str, tags: list[str] | None = None,
               parent: str = "") -> Design:
    folder = new_record(root, "design", design_template(root), title,
                        {"{{tags}}": ", ".join(tags or []), "{{parent}}": parent})
    return Design(folder)


def fork_design(root: Path, ref: str, title: str, tags: list[str] | None = None) -> Design:
    """A new design from an existing one: copies design.py and variants.yaml (and any other
    .py files next to them), sets `parent`. The notebook and README start fresh."""
    src = Design(find_record(root, "design", ref))
    d = new_design(root, title, tags, parent=src.id)
    for f in sorted(src.path.glob("*.py")) + [src.path / "variants.yaml"]:
        if f.exists():
            shutil.copy2(f, d.path / f.name)
    return d


__all__ = ["Design", "VariantError", "fork_design", "new_design", "resolve_variants", "STATUSES"]
