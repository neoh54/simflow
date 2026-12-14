"""Tapeout records: dies, each a frame with design variants placed on it.

    tapeouts/CQ-T003_2026-12_fab-run-12/
    ├── README.md        status (draft -> released -> fabricated -> measured | abandoned),
    │                    fab, what this tapeout tests
    ├── tapeout.yaml     process + dies: frame + placements
    ├── dies.py          frame builders of this tapeout (or use components/ / ZHK's frame)
    ├── tapeout.ipynb
    └── build/           <die>.gds, <die>.png, build.yaml   (regenerable, not in git)

tapeout.yaml:

    process: fabx_nb2026        # assets/processes/<name>.yaml (default: [designs] default_process)
    margin: 20                  # keep-out around each placed footprint, um (default 20)
    footprint: bbox             # bbox | hull | exact
    dies:
      A:
        frame: {builder: "dies.py:frame_std", params: {size: [5000, 5000], label: "{ref}"}}
        place:
          q1: {design: CQ-D007, variant: wide_gap, anchor: center, at: [1200, 800], rot: 0}

- A frame builder "file.py:function" is looked up in the tapeout's folder first, then the
  project root; "package.module:function" is imported. String params may use {tapeout},
  {die} and {ref} (CQ-T003-A).
- Every problem of every die (references, anchors, placement, rules, cell names) is
  reported together, before any file is written.
"""
from __future__ import annotations

import hashlib
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .design import Design, VariantError
from .layout import Process, backend_versions, cell_name, load_backend, load_process
from .project import PKG_DATA, purge_project_modules, settings, templates_dir, user_dir
from .records import Record, find_record, id_prefix, link_data, new_record

DIE_NAME = re.compile(r"^[A-Za-z0-9]+$")            # CQ-T003-A
PLACEMENT_NAME = re.compile(r"^[A-Za-z0-9_]+$")     # CQ-T003-A/q1, and a GDS cell namespace
PLACE_KEYS = {"design", "variant", "anchor", "at", "rot", "mirror"}
TAPEOUT_FUNCTIONS = ("anchors", "place", "footprint", "compose", "usable_area")
STATUSES = ("draft", "released", "fabricated", "measured", "abandoned")


class TapeoutError(ValueError):
    """Problems found in a tapeout; `.problems` lists them all."""

    def __init__(self, source: str, problems: list[str]):
        self.problems = problems
        super().__init__(f"{source}: {len(problems)} problem(s):\n" +
                         "\n".join(f"  - {p}" for p in problems))


@dataclass
class Placement:
    name: str
    design: str            # the design's ID
    variant: str
    anchor: str
    at: tuple[float, float]
    rot: float = 0.0
    mirror: bool = False
    params: dict = field(default_factory=dict)
    design_path: Path | None = None


@dataclass
class Die:
    name: str
    frame_builder: str
    frame_params: dict
    placements: dict[str, Placement]


# --------------------------------------------------------------------- parsing
def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def parse_tapeout(t: "Tapeout") -> tuple[dict, dict[str, Die], list[str]]:
    """tapeout.yaml -> (settings, dies, problems). Resolves designs and variants."""
    f = t.path / "tapeout.yaml"
    problems: list[str] = []
    try:
        data = yaml.safe_load(f.read_text()) or {}
    except yaml.YAMLError as e:
        raise TapeoutError(str(f), [f"not valid YAML: {e}"]) from None
    if not isinstance(data, dict):
        raise TapeoutError(str(f), ["expected a mapping"])
    extra = set(data) - {"process", "margin", "footprint", "dies", "notes"}
    if extra:
        problems.append(f"unknown key(s) {sorted(extra)}; allowed: process, margin, footprint, "
                        f"dies, notes")
    opts = {"process": data.get("process"), "margin": data.get("margin", 20.0),
            "footprint": data.get("footprint", "bbox")}
    if not _num(opts["margin"]) or opts["margin"] < 0:
        problems.append(f"margin: expected a number >= 0, got {opts['margin']!r}")
    if opts["footprint"] not in ("bbox", "hull", "exact"):
        problems.append(f"footprint: {opts['footprint']!r}; choose bbox, hull or exact")

    raw_dies = data.get("dies")
    if not isinstance(raw_dies, dict) or not raw_dies:
        problems.append("dies: expected a mapping of die name -> {frame, place}")
        raw_dies = {}
    dies: dict[str, Die] = {}
    designs: dict[str, Design | None] = {}
    for dname, d in raw_dies.items():
        dname = str(dname)
        where = f"dies.{dname}"
        if not DIE_NAME.match(dname):
            problems.append(f"{where}: die names are letters and digits (A, B, D1)")
        if not isinstance(d, dict):
            problems.append(f"{where}: expected {{frame, place}}")
            continue
        if set(d) - {"frame", "place"}:
            problems.append(f"{where}: unknown key(s) {sorted(set(d) - {'frame', 'place'})}")
        fr = d.get("frame")
        if not isinstance(fr, dict) or not isinstance(fr.get("builder"), str) or ":" not in fr["builder"]:
            problems.append(f"{where}.frame: expected {{builder: 'dies.py:function', params: {{...}}}}")
            fr = {"builder": "", "params": {}}
        fparams = fr.get("params") or {}
        if not isinstance(fparams, dict):
            problems.append(f"{where}.frame.params: expected a mapping")
            fparams = {}
        ref = f"{t.id}-{dname}"
        subst = {}
        for k, v in fparams.items():
            if isinstance(v, str):
                try:
                    v = v.format(tapeout=t.id, die=dname, ref=ref)
                except (KeyError, IndexError, ValueError):
                    problems.append(f"{where}.frame.params.{k}: {v!r}: only {{tapeout}}, {{die}} "
                                    f"and {{ref}} can be filled in (write {{{{ }}}} for braces)")
            subst[k] = v
        fparams = subst
        placements = {}
        raw_place = d.get("place") or {}
        if not isinstance(raw_place, dict):
            problems.append(f"{where}.place: expected a mapping of placement name -> {{design, ...}}")
            raw_place = {}
        for pname, p in raw_place.items():
            pname = str(pname)
            pw = f"{where}.place.{pname}"
            if not PLACEMENT_NAME.match(pname):
                problems.append(f"{pw}: placement names are letters, digits and _ (q1, tl_2)")
            if not isinstance(p, dict):
                problems.append(f"{pw}: expected {{design, variant, anchor, at, rot, mirror}}")
                continue
            if set(p) - PLACE_KEYS:
                problems.append(f"{pw}: unknown key(s) {sorted(set(p) - PLACE_KEYS)}; "
                                f"allowed: {', '.join(sorted(PLACE_KEYS))}")
            at = p.get("at")
            if not (isinstance(at, (list, tuple)) and len(at) == 2 and all(map(_num, at))):
                problems.append(f"{pw}.at: expected [x, y], got {at!r}")
                at = (0, 0)
            rot = p.get("rot", 0)
            if not _num(rot):
                problems.append(f"{pw}.rot: expected degrees, got {rot!r}")
                rot = 0
            mirror = p.get("mirror", False)
            if not isinstance(mirror, bool):
                problems.append(f"{pw}.mirror: expected true or false, got {mirror!r}")
                mirror = False
            anchor = p.get("anchor", "center")
            if not isinstance(anchor, str):
                problems.append(f"{pw}.anchor: expected an anchor name, got {anchor!r}")
                anchor = "center"
            dref, variant = p.get("design"), str(p.get("variant", "default"))
            design = None
            if not dref:
                problems.append(f"{pw}.design: missing (a design ID such as "
                                f"{id_prefix(t.root, 'design')}001)")
            else:
                key = str(dref)
                if key not in designs:
                    try:
                        designs[key] = Design(find_record(t.root, "design", key))
                    except FileNotFoundError:
                        designs[key] = None
                design = designs[key]
                if design is None:
                    problems.append(f"{pw}.design: no design {dref!r}")
            params = {}
            if design is not None:
                try:
                    params = design.params(variant)
                except VariantError as e:
                    problems.append(f"{pw}.variant: {e}")
            placements[pname] = Placement(
                pname, design.id if design else str(dref), variant, anchor,
                (float(at[0]), float(at[1])), float(rot), mirror, params,
                design.path if design else None)
        dies[dname] = Die(dname, fr["builder"], fparams, placements)
    return opts, dies, problems


# ------------------------------------------------------------ placement checks
def placement_problems(footprints: dict[str, list], usable: list) -> list[str]:
    """Every footprint (polygons) inside the usable area (rings: outside, then holes), and
    no two footprints overlapping. Uses shapely (imported here only)."""
    try:
        from shapely.geometry import Polygon
        from shapely.ops import unary_union
    except ImportError:   # pragma: no cover
        raise ImportError("tapeout placement checks need shapely (or a layout backend with "
                          "placement_problems)") from None
    area = Polygon(usable[0], usable[1:]) if usable else Polygon()
    shapes = {n: unary_union([Polygon(p) for p in polys]) for n, polys in footprints.items()}
    out = []
    for n, s in shapes.items():
        if s.is_empty:
            out.append(f"{n}: empty footprint (nothing to place?)")
        elif not s.within(area):
            out.append(f"{n} is not inside the die's usable area "
                       f"({s.difference(area).area:.4g} um² outside)")
    names = sorted(shapes)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            if shapes[a].intersects(shapes[b]) and shapes[a].intersection(shapes[b]).area > 0:
                out.append(f"{a} overlaps {b} (margins included)")
    return out


def cell_name_problems(names: list[str], policy: dict | None) -> list[str]:
    if not policy:
        return []
    out = []
    charset, max_len = policy.get("charset"), policy.get("max_len")
    for n in names:
        if charset and not re.fullmatch(f"[{charset}]+", n):
            out.append(f"cell name {n!r} has characters outside [{charset}]")
        if max_len and len(n) > max_len:
            out.append(f"cell name {n!r} is {len(n)} characters (max {max_len})")
    return out


def top_cell_name(tapeout_id: str, die: str, policy: dict | None,
                  template: str = "{tapeout}_{die}", project: str = "") -> str:
    """The process's top_cell template (default <tapeout>_<die>), with characters the fab's
    charset (default: letters, digits, _) doesn't allow replaced by _."""
    name = template.format(tapeout=tapeout_id, die=die, project=project)
    charset = (policy or {}).get("charset")
    if charset:
        return "".join(c if re.fullmatch(f"[{charset}]", c) else "_" for c in name)
    return cell_name(name)


# --------------------------------------------------------------------- record
def _sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _plain(x):
    if isinstance(x, dict):
        return {str(k): _plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_plain(v) for v in x]
    return x.item() if hasattr(x, "item") else x


@dataclass
class BuiltDie:
    name: str
    layout: object
    top_cell: str
    size: list
    placements: dict[str, dict]
    labels: dict


class Tapeout(Record):
    kind = "tapeout"

    @property
    def build_dir(self) -> Path:
        return self.path / "build"

    def spec(self) -> tuple[dict, dict[str, Die]]:
        """(options, dies) from tapeout.yaml; raises TapeoutError listing every problem."""
        opts, dies, problems = parse_tapeout(self)
        if problems:
            raise TapeoutError(str(self.path / "tapeout.yaml"), problems)
        return opts, dies

    def process(self, name: str | None = None) -> Process:
        opts, _, _ = parse_tapeout(self)
        return load_process(self.root, name or opts["process"])

    def frame_builder(self, builder: str) -> str:
        file, _, fn = builder.rpartition(":")
        if file.endswith(".py"):
            local = self.path / file
            if local.exists():
                return f"{local.relative_to(self.root).as_posix()}:{fn}"
        return builder

    def layouts(self, dies: list[str] | None = None, process: str | None = None,
                backend=None) -> tuple[Process, dict[str, BuiltDie]]:
        """Build and check the dies (default: all), in memory. Raises TapeoutError with every
        problem of every die; nothing is written."""
        backend = backend or load_backend(self.root)
        missing = [f for f in TAPEOUT_FUNCTIONS if not callable(getattr(backend, f, None))]
        if missing:
            raise TypeError(f"the layout backend lacks {', '.join(missing)}, which tapeouts need")
        opts, all_dies, problems = parse_tapeout(self)
        try:
            proc = load_process(self.root, process or opts["process"])
        except ValueError as e:
            problems.append(f"process: {e}")
            proc = None
        names = list(dies or all_dies)
        problems += [f"no die {d!r} (dies: {', '.join(all_dies)})" for d in names
                     if d not in all_dies]
        if problems:
            raise TapeoutError(str(self.path / "tapeout.yaml"), problems)

        purge_project_modules(self.root)
        policy = proc.cell_names
        cache: dict = {}
        built: dict[str, BuiltDie] = {}
        problems = []
        checker = getattr(backend, "placement_problems", None) or placement_problems
        for dname in names:
            die = all_dies[dname]
            ref = f"{self.id}-{dname}"
            try:
                frame = backend.build(self.frame_builder(die.frame_builder), die.frame_params,
                                      root=self.root)
            except Exception as e:  # noqa: BLE001
                problems.append(f"{ref}: frame {die.frame_builder}: {type(e).__name__}: {e}")
                continue
            usable = None
            try:
                usable = backend.usable_area(frame)
            except ValueError as e:
                problems.append(f"{ref}: frame {die.frame_builder}: {e}")
            placed, footprints, info, labels = [], {}, {}, {}
            for p in die.placements.values():
                key = (p.design, p.variant)
                if key not in cache:
                    try:
                        cache[key] = backend.build(
                            f"{p.design_path.relative_to(self.root).as_posix()}/design.py:build",
                            p.params, root=self.root)
                    except Exception as e:  # noqa: BLE001
                        cache[key] = e
                lay = cache[key]
                if isinstance(lay, Exception):
                    problems.append(f"{ref}/{p.name}: building {p.design}:{p.variant}: "
                                    f"{type(lay).__name__}: {lay}")
                    continue
                anchors = backend.anchors(lay)
                if p.anchor not in anchors:
                    problems.append(f"{ref}/{p.name}: {p.design}:{p.variant} has no anchor "
                                    f"{p.anchor!r} (anchors: {', '.join(sorted(anchors)) or 'none'})")
                    continue
                moved = backend.place(lay, p.anchor, p.at, p.rot, p.mirror, namespace=p.name)
                fp = backend.footprint(moved, margin=opts["margin"], mode=opts["footprint"])
                footprints[p.name] = fp
                placed.append(moved)
                labels[p.name] = tuple(p.at)
                info[p.name] = {"design": p.design, "variant": p.variant, "params": p.params,
                                "anchor": p.anchor, "at": list(p.at), "rot": p.rot,
                                "mirror": p.mirror, "footprint": _plain(fp)}
            if usable is not None and footprints:
                problems += [f"{ref}: {m}" for m in checker(footprints, usable)]
            top = top_cell_name(self.id, dname, policy, proc.deliverable("top_cell"),
                                settings(self.root)["name"])
            try:
                die_layout = backend.compose(frame, placed, top_cell=top)
            except ValueError as e:
                problems.append(f"{ref}: {e}")
                continue
            check = getattr(backend, "check", None)
            if callable(check):
                for v in check(die_layout, proc.layers, proc.rules):
                    v = _plain(v)
                    if v.get("rule") == "layer_map":
                        problems.append(f"{ref}: layer {v['layer']!r} is not in process "
                                        f"{proc.name!r} (near {v.get('location')})")
                    else:
                        problems.append(f"{ref}: {v['rule']} on {v['layer']}: {v['value']:.4g} < "
                                        f"{v['limit']} um near {v.get('location')}")
            cn = getattr(backend, "cell_names", None)
            if callable(cn):
                problems += [f"{ref}: {m}" for m in cell_name_problems(cn(die_layout, top), policy)]
            size = None
            fp_frame = backend.footprint(frame, margin=0, mode="bbox")
            if fp_frame:
                xs = [x for x, _ in fp_frame[0]]
                ys = [y for _, y in fp_frame[0]]
                size = [float(max(xs) - min(xs)), float(max(ys) - min(ys))]
            built[dname] = BuiltDie(dname, die_layout, top, size, info, labels)
        if problems:
            raise TapeoutError(f"{self.id}", problems)
        return proc, built

    def check(self, dies: list[str] | None = None, process: str | None = None) -> list[str]:
        """Every problem of the dies, or [] (builds in memory, writes nothing)."""
        try:
            self.layouts(dies, process)
        except TapeoutError as e:
            return e.problems
        return []

    def build(self, dies: list[str] | None = None, process: str | None = None,
              preview: bool = True) -> dict:
        """Check every die first; then write build/<die>.gds (the process's layer map, top
        cell <tapeout>_<die>), <die>.png with placement names, and build.yaml."""
        backend = load_backend(self.root)
        proc, built = self.layouts(dies, process, backend)
        out = self.build_dir
        if not out.exists():
            link_data(self.root, "tapeout", self.path, "build")
        record_file = out / "build.yaml"
        record = (yaml.safe_load(record_file.read_text()) or {}) if record_file.exists() else {}
        record.update(tapeout=self.id, process={"name": proc.name, "sha256": proc.sha256},
                      versions=backend_versions(backend))
        record.setdefault("dies", {})
        kw = {"cell_names": proc.cell_names} if proc.cell_names else {}
        for dname, b in built.items():
            gds, tmp = out / f"{dname}.gds", out / f".{dname}.gds.tmp"
            tmp.unlink(missing_ok=True)
            backend.write_gds(b.layout, tmp, proc.layers, b.top_cell, **kw)
            os.replace(tmp, gds)
            entry = {"gds": gds.name, "top_cell": b.top_cell, "sha256": _sha256(gds),
                     "size": b.size, "built": time.strftime("%Y-%m-%dT%H:%M:%S"),
                     "placements": b.placements}
            if preview:
                png, tmp = out / f"{dname}.png", out / f".{dname}.png.tmp.png"
                tmp.unlink(missing_ok=True)
                backend.preview(b.layout, tmp, labels=b.labels)
                os.replace(tmp, png)
                entry["preview"] = png.name
            record["dies"][dname] = entry
        record["dies"] = dict(sorted(record["dies"].items()))
        record_file.write_text(yaml.safe_dump(_plain(record), sort_keys=False))
        return record


# ------------------------------------------------------------------------ new
def tapeout_template(root: Path) -> Path:
    for d in (templates_dir(root) / "record_types" / "tapeout",
              user_dir() / "record_types" / "tapeout",
              PKG_DATA / "record_types" / "tapeout"):
        if (d / "tapeout.yaml").exists():
            return d
    raise FileNotFoundError("no tapeout template")   # pragma: no cover


def new_tapeout(root: Path, title: str, tags: list[str] | None = None,
                process: str = "") -> Tapeout:
    from .layout import design_settings
    process = process or design_settings(root)["default_process"] or "example"
    folder = new_record(root, "tapeout", tapeout_template(root), title,
                        {"{{tags}}": ", ".join(tags or []), "{{process}}": process,
                         "{{design_prefix}}": id_prefix(root, "design")})
    return Tapeout(folder)


def fork_tapeout(root: Path, ref: str, title: str, tags: list[str] | None = None) -> Tapeout:
    """A new draft tapeout from an existing one (e.g. a released one, to change it): copies
    tapeout.yaml and the .py files, sets `parent` and the process."""
    import shutil
    from .records import set_frontmatter
    src = Tapeout(find_record(root, "tapeout", ref))
    opts, _, _ = parse_tapeout(src)
    t = new_tapeout(root, title, tags, opts.get("process") or "")
    for f in sorted(src.path.glob("*.py")) + [src.path / "tapeout.yaml"]:
        if f.exists():
            shutil.copyfile(f, t.path / f.name)      # copyfile: not the read-only mode
    set_frontmatter(t.path / "README.md", parent=src.id)
    return t


__all__ = ["Tapeout", "TapeoutError", "fork_tapeout", "new_tapeout", "placement_problems",
           "STATUSES"]
