"""Records: the folders a project is made of, one per study, design or tapeout.

Every record kind works the same way:

    <kind dir>/<ID>_<YYYY-MM>_<slug>/     e.g. studies/CQ-S012_2026-12_gap-vs-length/
        README.md       YAML front-matter (id, title, status, created, tags, ...) + prose
        <marker file>   what makes the folder a record of this kind (study.yaml, ...)

- IDs are sequential per kind and project, never reused: CQ-S001, CQ-D001, CQ-T001.
- A record is found by its full ID, its ID without the project prefix, its number, or a
  path (`find_record`).
- References to parts of records share one syntax (`parse_ref`):
      CQ-D007:wide_gap      a design's variant
      CQ-T003-A             a tapeout's die
      CQ-T003-A/q1          a placement on that die
"""
from __future__ import annotations

import hashlib
import re
import shutil
import time
from dataclasses import dataclass
from pathlib import Path

import yaml

from .project import KINDS, PKG_DATA, data_dir, find_root, kind_dir, settings, templates_dir, user_dir

MARKERS = {"study": "study.yaml", "design": "design.py", "tapeout": "tapeout.yaml"}


# --------------------------------------------------------------- front-matter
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


def set_frontmatter(readme: Path, **values) -> None:
    """Set front-matter keys in place, keeping comments and the rest of the file: a key's
    line is replaced (its trailing comment kept), a missing key is added at the end."""
    text = readme.read_text()
    if not text.startswith("---"):
        raise ValueError(f"{readme} has no front-matter")
    _, fm, body = text.split("---", 2)
    lines = fm.strip("\n").split("\n")
    for k, v in values.items():
        val = yaml.safe_dump(v, default_flow_style=True).strip().removesuffix("\n...").strip()
        for i, line in enumerate(lines):
            if line.startswith(f"{k}:"):
                new = f"{k}: {val}"
                col = line.find(" #")              # keep a trailing comment in its column
                if col >= 0:
                    new = (new.ljust(col) if len(new) < col else new) + " " + line[col:].lstrip()
                lines[i] = new
                break
        else:
            lines.append(f"{k}: {val}")
    readme.write_text("---\n" + "\n".join(lines) + "\n---" + body)


# ------------------------------------------------------------------------ IDs
def id_prefix(root: Path, kind: str) -> str:
    return settings(root)["ids"][kind]


def _folder_re(root: Path, kind: str) -> re.Pattern:
    return re.compile(rf"^({re.escape(id_prefix(root, kind))}(\d+))_")


def record_dirs(root: Path, kind: str) -> list[Path]:
    """The record folders of a kind: named <ID>_..., with the kind's marker file."""
    d = kind_dir(root, kind)
    if not d.is_dir():
        return []
    pat = _folder_re(root, kind)
    return sorted(p for p in d.iterdir()
                  if p.is_dir() and pat.match(p.name) and (p / MARKERS[kind]).exists())


def next_id(root: Path, kind: str = "study") -> str:
    """Next free ID of a kind. Counts every folder with the kind's ID pattern, record or not
    (e.g. one moved aside), so an ID is never handed out twice."""
    s, d = settings(root), kind_dir(root, kind)
    pat = _folder_re(root, kind)
    nums = [int(m.group(2)) for p in (d.iterdir() if d.is_dir() else []) if (m := pat.match(p.name))]
    return f"{id_prefix(root, kind)}{(max(nums) + 1 if nums else 1):0{s['id_digits']}d}"


def slugify(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:60]


def find_record(root: Path, kind: str, ref: str | Path) -> Path:
    """A record folder from a path, a full ID ('CQ-S012'), the ID without the project
    prefix ('S012'), or just the number ('012', '12')."""
    p = Path(ref)
    if (p / MARKERS[kind]).exists():
        return p.resolve()
    ref = str(ref)
    prefix = id_prefix(root, kind)
    dirs = record_dirs(root, kind)
    candidates = [ref, prefix + ref]
    if ref.isdigit():
        candidates.append(f"{prefix}{int(ref):0{settings(root)['id_digits']}d}")
    for c in candidates:
        hits = [d for d in dirs if d.name.startswith(c + "_")]
        if len(hits) == 1:
            return hits[0]
    hits = [d for d in dirs if re.search(rf"(^|[^0-9]){re.escape(ref)}_", d.name)]  # 'S012' in 'CQ-S012_'
    if len(hits) != 1:
        raise FileNotFoundError(f"{kind} {ref!r}: {len(hits)} matches "
                                f"{[h.name for h in hits]} in {kind_dir(root, kind)}")
    return hits[0]


# ----------------------------------------------------------------- references
@dataclass(frozen=True)
class Ref:
    """A parsed reference: a record, optionally a part of it."""
    kind: str
    id: str
    die: str | None = None        # tapeouts: CQ-T003-A
    placement: str | None = None  # tapeouts: CQ-T003-A/q1
    variant: str | None = None    # designs:  CQ-D007:wide_gap

    def __str__(self) -> str:
        s = self.id
        if self.die:
            s += f"-{self.die}"
        if self.placement:
            s += f"/{self.placement}"
        if self.variant:
            s += f":{self.variant}"
        return s


_REF_RE = re.compile(r"^(?P<id>.+?\d+)(?:-(?P<die>[A-Za-z0-9]+))?(?:/(?P<placement>[\w.-]+))?"
                     r"(?::(?P<variant>[\w.-]+))?$")


def parse_ref(root: Path, ref: str) -> Ref:
    """'CQ-D007:wide_gap' / 'CQ-T003-A/q1' / 'CQ-S012' -> Ref. The kind comes from the ID
    prefix; dies and placements only exist on tapeouts, variants only on designs."""
    m = _REF_RE.match(str(ref).strip())
    if not m:
        raise ValueError(f"not a record reference: {ref!r}")
    rid = m["id"]
    ids = settings(root)["ids"]
    # longest prefix first, so 'CQ-S' isn't taken for a prefix 'CQ-S2'
    for kind, prefix in sorted(ids.items(), key=lambda kv: -len(kv[1])):
        if rid.startswith(prefix) and rid[len(prefix):].isdigit():
            break
    else:
        # a short ID without the project part: 'D007' for 'CQ-D007' (if only one kind fits)
        short = re.match(r"^(.*?)(\d+)$", rid)
        fits = [(k, p) for k, p in ids.items()
                if short and short[1] and p.endswith(short[1]) and len(p) > len(short[1])]
        if len(fits) != 1:
            raise ValueError(f"{ref!r}: {rid!r} has none of this project's ID prefixes {ids}")
        kind, prefix = fits[0]
        rid = prefix[:-len(short[1])] + rid
    r = Ref(kind, rid, m["die"], m["placement"], m["variant"])
    if (r.die or r.placement) and kind != "tapeout":
        raise ValueError(f"{ref!r}: dies and placements belong to tapeouts, {rid} is a {kind}")
    if r.placement and not r.die:
        raise ValueError(f"{ref!r}: a placement needs its die, e.g. {rid}-A/{r.placement}")
    if r.variant and kind != "design":
        raise ValueError(f"{ref!r}: variants belong to designs, {rid} is a {kind}")
    return r


# --------------------------------------------------------------------- record
class Record:
    """A record folder. Subclasses set `kind` (and add what their kind can do)."""
    kind: str = ""

    def __init__(self, path: str | Path):
        self.path = Path(path).resolve()
        if not (self.path / MARKERS[self.kind]).exists():
            raise FileNotFoundError(f"{self.path} has no {MARKERS[self.kind]}")
        self.root = find_root(self.path)

    @classmethod
    def open(cls, ref: str | Path = ".", root: Path | None = None):
        """A path to a record folder, '.', or an ID (see find_record)."""
        p = Path(ref)
        if (p / MARKERS[cls.kind]).exists():
            return cls(p)
        return cls(find_record(root or find_root(), cls.kind, ref))

    @property
    def name(self) -> str:
        return self.path.name

    @property
    def id(self) -> str:
        return str(self.meta.get("id") or self.name.split("_")[0])

    @property
    def meta(self) -> dict:
        return read_frontmatter(self.path / "README.md")

    def __repr__(self) -> str:
        m = self.meta
        return f"{type(self).__name__}({self.name!r}, status={m.get('status')})"


# ----------------------------------------------------------------- scaffolding
TEXT_SUFFIXES = {".md", ".yaml", ".yml", ".toml", ".py", ".ipynb", ".txt", ".sh", ".edp"}


def fill(folder: Path, subs: dict) -> None:
    """Replace {{placeholders}} in every text file under `folder`."""
    for f in folder.rglob("*"):
        if f.is_file() and f.suffix in TEXT_SUFFIXES:
            try:
                t = f.read_text()
            except UnicodeDecodeError:
                continue
            for k, v in subs.items():
                t = t.replace(k, v)
            f.write_text(t)


def new_record(root: Path, kind: str, template: Path, title: str,
               subs: dict | None = None) -> Path:
    """Create the next record of `kind` from a template folder: copies it to
    <kind dir>/<ID>_<YYYY-MM>_<slug>/ and fills {{id}} {{title}} {{slug}} {{created}}
    {{project}} plus `subs`. Returns the folder."""
    rid = next_id(root, kind)
    slug = slugify(title)
    folder = kind_dir(root, kind) / f"{rid}_{time.strftime('%Y-%m')}_{slug}"
    folder.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(template, folder)
    fill(folder, {"{{id}}": rid, "{{title}}": title, "{{slug}}": slug,
                  "{{created}}": time.strftime("%Y-%m-%d"), "{{project}}": settings(root)["name"],
                  **(subs or {})})
    return folder


def record_template(root: Path, kind: str) -> Path:
    """A design/tapeout record template: project > user > built-in."""
    for base in (templates_dir(root), user_dir(), PKG_DATA):
        d = base / "record_types" / kind
        if (d / MARKERS[kind]).exists():
            return d
    raise FileNotFoundError(f"no {kind} template")   # pragma: no cover


def _sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _plain(x):
    """YAML-safe copy of a backend value (tuples, numpy numbers -> lists, floats)."""
    if isinstance(x, dict):
        return {str(k): _plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_plain(v) for v in x]
    return x.item() if hasattr(x, "item") else x


def link_data(root: Path, kind: str, folder: Path, name: str, legacy_runs: bool = False) -> Path:
    """Make <folder>/<name> (e.g. runs/, build/) a folder, or, with data_root set, a symlink
    to <data_root>/<kind dir>/<folder name>/<name>. `legacy_runs`: with only the older
    runs_root set, link to <runs_root>/<project>/<folder name> itself (studies' runs/)."""
    target = data_dir(root, kind, folder.name)
    link = folder / name
    if target is None:
        link.mkdir(exist_ok=True)
        return link
    if not settings(root)["data_root"] and legacy_runs:
        pass                       # runs_root: the data folder *is* the runs folder
    else:
        target = target / name
    target.mkdir(parents=True, exist_ok=True)
    link.symlink_to(target, target_is_directory=True)
    return link


__all__ = ["KINDS", "MARKERS", "Record", "Ref", "fill", "find_record", "id_prefix", "link_data",
           "new_record", "next_id", "parse_ref", "read_frontmatter", "record_dirs", "record_template",
           "slugify"]
