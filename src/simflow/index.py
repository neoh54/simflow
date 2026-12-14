"""Generated indexes (never written by workers; always rebuildable).

studies/<study>/runs.parquet   one row per run: meta + full flattened config + results
<kind dir>/index.parquet       one row per record (studies/, designs/, tapeouts/):
                               README front-matter (+ run counts for studies)
<kind dir>/INDEX.md            same, human-readable (worth committing)
"""
from __future__ import annotations

import json
from pathlib import Path

import polars as pl
from omegaconf import OmegaConf

from .config import flatten, to_plain
from .project import KINDS, kind_dir, studies_dir
from .records import record_dirs
from .study import Study, read_frontmatter

META_COLS = ["run", "id", "group", "tags", "status", "current", "failed_stage", "error", "started",
             "finished", "duration_s", "git_commit", "git_dirty", "path"]


def _harmonize(rows: list[dict]) -> list[dict]:
    """Make each column a single type: int+float -> float, anything mixed with str -> str."""
    kinds: dict[str, set] = {}
    for r in rows:
        for k, v in r.items():
            if v is not None:
                kinds.setdefault(k, set()).add(
                    "bool" if isinstance(v, bool) else "num_i" if isinstance(v, int)
                    else "num_f" if isinstance(v, float) else "str")
    for k, ks in kinds.items():
        if len(ks) <= 1:
            continue
        to = float if ks <= {"num_i", "num_f"} else str
        for r in rows:
            if r.get(k) is not None:
                r[k] = to(r[k])
    return rows


def _row(study_dir: Path, rd: Path, current_hashes: set) -> dict:
    cfg = to_plain(OmegaConf.load(rd / "config.yaml"))
    run = cfg.pop("run", {})
    meta = json.loads((rd / "meta.json").read_text()) if (rd / "meta.json").exists() else {}
    summ = json.loads((rd / "summary.json").read_text()) if (rd / "summary.json").exists() else {}
    env = meta.get("env") or {}
    row = {
        "run": rd.name, "id": run.get("id"), "group": run.get("group"),
        "tags": ",".join(run.get("tags") or []), "status": meta.get("status"),
        "current": meta.get("config_hash") in current_hashes,   # False = no longer in study.yaml
        "failed_stage": meta.get("failed_stage"), "error": meta.get("error"),
        "started": meta.get("started"), "finished": meta.get("finished"),
        "duration_s": meta.get("duration_s"),
        "git_commit": (env.get("git") or {}).get("commit"),
        "git_dirty": (env.get("git") or {}).get("dirty"),
        "path": str(rd.relative_to(study_dir)),
    }
    row.update({f"tool.{k}": v for k, v in (env.get("tools") or {}).items()})
    row.update(flatten(cfg))
    for k, v in (run.get("swept") or {}).items():   # swept list entries get their own column
        row.setdefault(k, v)
    row.update(flatten(summ, "res."))
    return row


def build_study_index(study: Study) -> pl.DataFrame:
    current = {p.config_hash for p in study.points()}
    rows = _harmonize([_row(study.path, rd, current) for rd in study.run_dirs()])
    if not rows:
        return pl.DataFrame({"run": [], "status": []}, schema={"run": pl.String, "status": pl.String})
    df = pl.from_dicts(rows, infer_schema_length=None)
    order = [c for c in META_COLS if c in df.columns]
    rest = [c for c in df.columns if c not in order]
    res = sorted(c for c in rest if c.startswith("res."))
    tool = sorted(c for c in rest if c.startswith("tool."))
    cfg = [c for c in rest if c not in res and c not in tool]
    df = df.select(order + cfg + res + tool).sort("id")
    df.write_parquet(study.path / "runs.parquet")
    return df


_BASE = ("id", "folder", "title", "status", "created", "tags", "related")


def _record_row(d: Path) -> dict:
    fm = read_frontmatter(d / "README.md")
    row = {"id": str(fm.get("id", d.name.split("_")[0])), "folder": d.name,
           "title": fm.get("title", ""), "status": fm.get("status", ""),
           "created": str(fm.get("created", ""))}
    for k, v in fm.items():          # tags, related and kind-specific keys (type, parent, ...)
        if k not in row:
            row[k] = ",".join(map(str, v)) if isinstance(v, list) else ("" if v is None else str(v))
    row.setdefault("tags", "")
    row.setdefault("related", "")
    return row


def build_index(root: Path, kind: str = "study") -> pl.DataFrame:
    """Rebuild <kind dir>/index.parquet and INDEX.md from the records' READMEs.
    A kind with no records and no folder writes nothing."""
    kdir = kind_dir(root, kind)
    rows = []
    for d in record_dirs(root, kind):
        row = _record_row(d)
        if kind == "design":
            try:
                from .design import Design
                row["variants"] = ",".join(Design(d).variants())
            except ValueError as e:          # a broken variants.yaml shouldn't hide the record
                row["variants"] = f"(error: {e})"
        if kind == "study":
            statuses = [json.loads(m.read_text()).get("status")
                        for m in d.glob("runs/*/*/meta.json")]
            row.setdefault("type", "")
            row.update(n_runs=len(statuses), n_done=statuses.count("done"),
                       n_failed=statuses.count("failed"))
        rows.append(row)
    if not rows and (kind != "study" or not kdir.is_dir()):
        return pl.DataFrame()
    df = pl.from_dicts(_harmonize(rows), infer_schema_length=None) if rows else pl.DataFrame()
    if rows:
        df.write_parquet(kdir / "index.parquet")
    _write_index_md(kdir, kind, rows)
    return df


def build_studies_index(root: Path) -> pl.DataFrame:
    return build_index(root, "study")


def build_indexes(root: Path) -> dict[str, pl.DataFrame]:
    return {k: build_index(root, k) for k in KINDS}


_MD_EXTRA = {   # kind -> [(header, row -> text)]
    "study": [("Type", lambda r: r.get("type", "")),
              ("Runs (done/failed/total)", lambda r: f"{r['n_done']}/{r['n_failed']}/{r['n_runs']}")],
    "design": [("Parent", lambda r: r.get("parent", "")),
               ("Variants", lambda r: r.get("variants", "").replace(",", ", "))],
    "tapeout": [("Process", lambda r: r.get("process", "")),
                ("Fab", lambda r: r.get("fab", ""))],
}


def _write_index_md(kdir: Path, kind: str, rows: list[dict]) -> None:
    extra = _MD_EXTRA.get(kind, [])
    heads = ["ID", "Title", "Status", "Created"] + [h for h, _ in extra] + ["Tags"]
    lines = [f"# {kdir.name.capitalize()}", "",
             "_Generated by `simflow index` — do not edit by hand._", "",
             "| " + " | ".join(heads) + " |", "|" + "---|" * len(heads)]
    for r in rows:
        cells = [f"[{r['id']}]({r['folder']}/README.md)", r["title"], r["status"], r["created"]]
        cells += [str(f(r)) for _, f in extra] + [r["tags"]]
        lines.append("| " + " | ".join(cells) + " |")
    (kdir / "INDEX.md").write_text("\n".join(lines) + "\n")


def all_runs(root: Path) -> pl.DataFrame:
    """Every run of every study in one frame (columns unioned; missing -> null)."""
    frames = []
    for f in sorted(studies_dir(root).glob("*/runs.parquet")):
        frames.append(pl.read_parquet(f).with_columns(pl.lit(f.parent.name).alias("study")))
    return pl.concat(frames, how="diagonal_relaxed") if frames else pl.DataFrame()


def all_records(kind: str = "study") -> pl.DataFrame:
    """Records of a kind across every registered project (see `simflow projects`)."""
    from .project import registered_projects
    frames = []
    for name, root in registered_projects().items():
        if (root / "simflow.toml").exists():
            df = build_index(root, kind)
            if len(df):
                frames.append(df.with_columns(pl.lit(name).alias("project"),
                                              pl.lit(str(root)).alias("project_root")))
    return pl.concat(frames, how="diagonal_relaxed") if frames else pl.DataFrame()


def all_studies() -> pl.DataFrame:
    """Studies of every registered project (see `simflow projects`)."""
    return all_records("study")
