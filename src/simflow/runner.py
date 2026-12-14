"""Planning and executing runs.

plan      : expand study.yaml -> create runs/<group>/<rNNN_label>/ with config.yaml
            (serial, so run numbers never collide). Existing identical points are reused.
run_one   : execute one run folder. Workers ONLY write inside their own folder,
            so it is safe to run many in parallel (e.g. a SLURM array).
run_study : plan + run all pending + rebuild index.

Inside a run, each stage writes <run>/<stage>/ via a temp folder + rename, and
ends with STAGE.json {key}. If an identical stage (same key) already exists in
another run of the same study, it is symlinked instead of recomputed.
"""
from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import shutil
import sys
import time
import traceback
import warnings
from pathlib import Path

from omegaconf import OmegaConf

from .config import hashed_part, stable_hash, to_plain
from .env import append_environment_txt, snapshot
from .project import purge_project_modules
from .study import Pipeline, Stage, Study, load_pipeline

RUN_RE = re.compile(r"^r(\d{3,})_")
# Layout of run folders / meta.json; bump on changes and keep reading old formats.
# 2: optional .<stage>.failed/ folders, meta.failed_dir, meta.stages[].fingerprint
FORMAT_VERSION = 2


# ------------------------------------------------------------------- helpers
def _read_json(p: Path, default=None):
    try:
        return json.loads(p.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return default if default is not None else {}


def _write_json(p: Path, obj) -> None:
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, default=str))
    tmp.replace(p)


def stage_key(stage: Stage, cfg: dict, keys: dict[str, str], fingerprint: str | None = None) -> str:
    obj = {"stage": stage.name, "version": stage.version,
           "cfg": hashed_part(cfg.get(stage.section)),
           "upstream": {u: keys[u] for u in stage.upstream}}
    if fingerprint is not None:   # only when set, so keys of stages without one don't change
        obj["fp"] = fingerprint
    return stable_hash(obj)


def stage_section(cfg_dc, stage: Stage, root: Path):
    """The stage's config section as handed to fn/fingerprint: a copy, plus `_root`
    (machine-specific, so never written to config.yaml; `_` keys are never hashed):
    the project root, or <root>/<_source> for a released design reference."""
    sec = OmegaConf.create(to_plain(cfg_dc[stage.section]) if stage.section in cfg_dc else {})
    # a released design reference builds from the tapeout's frozen source (refs.py)
    sec["_root"] = str(root / sec["_source"]) if sec.get("_source") else str(root)
    return sec


def stage_fingerprint(stage: Stage, section, memo: dict | None = None) -> str | None:
    """The stage's fingerprint for this section, or None. `memo` reuses values within one
    launch: many runs share a section (e.g. the same design), and files don't change
    while a launch runs."""
    fn = stage.fingerprint_fn()
    if fn is None:
        return None
    if memo is None:
        return str(fn(section))
    k = (stage.name, stable_hash(to_plain(section)))
    if k not in memo:
        memo[k] = str(fn(section))
    return memo[k]


def stale_stages(run_dir: Path, pipeline: Pipeline, root: Path, memo: dict | None = None) -> list[str]:
    """Stages of a finished run whose key changed since it ran: a fingerprinted input was
    edited, or a stage `version` was bumped. The config itself can't have changed (that
    would be another point). Stages whose fingerprint can't be computed count as stale,
    so running the run reports the error."""
    done = _read_json(run_dir / "meta.json").get("stages", {})
    cfg_dc = OmegaConf.load(run_dir / "config.yaml")
    cfg = to_plain(cfg_dc)
    keys: dict[str, str] = {}
    for i, st in enumerate(pipeline.stages):
        try:
            fp = stage_fingerprint(st, stage_section(cfg_dc, st, root), memo)
        except Exception:  # noqa: BLE001
            return [s.name for s in pipeline.stages[i:]]
        keys[st.name] = stage_key(st, cfg, keys, fp)
    return [n for n, k in keys.items() if done.get(n, {}).get("key") != k]


def stage_cache(study_dir: Path) -> dict[tuple[str, str], Path]:
    """(stage, key) -> real (non-symlink) finished stage folder within a study."""
    cache = {}
    for sj in (study_dir / "runs").glob("*/*/*/STAGE.json"):
        d = sj.parent
        if not d.is_symlink():
            info = _read_json(sj)
            cache[(info.get("stage"), info.get("key"))] = d
    return cache


# ---------------------------------------------------------------------- plan
def plan(study: Study, dry_run: bool = False, group: str | None = None) -> list[dict]:
    """Returns [{group, label, run_dir, status, new}] for every point of the study."""
    existing = {}  # config_hash -> run_dir
    max_n = 0
    for rd in study.run_dirs():
        m = RUN_RE.match(rd.name)
        if m:
            max_n = max(max_n, int(m.group(1)))
        h = _read_json(rd / "meta.json").get("config_hash")
        if h:
            existing[h] = rd
    for rd in (study.path / "_trash").glob("*/r*"):     # never reuse a trashed run number
        if m := RUN_RE.match(rd.name):
            max_n = max(max_n, int(m.group(1)))
    out = []
    for p in study.points():
        if group and p.group != group:
            continue
        if p.config_hash in existing:
            rd = existing[p.config_hash]
            out.append({"group": p.group, "label": rd.name, "run_dir": rd, "new": False,
                        "status": _read_json(rd / "meta.json").get("status", "?")})
            continue
        max_n += 1
        rd = study.runs_dir / p.group / f"r{max_n:03d}_{p.label}"
        existing[p.config_hash] = rd
        out.append({"group": p.group, "label": rd.name, "run_dir": rd, "new": True,
                    "status": "new"})
        if dry_run:
            continue
        rd.mkdir(parents=True)
        cfg = to_plain(p.cfg)
        cfg["run"] = {"id": rd.name.split("_")[0], "name": rd.name, "study": study.name,
                      "group": p.group, "tags": p.tags, "swept": p.swept}
        OmegaConf.save(OmegaConf.create(cfg), rd / "config.yaml")
        _write_json(rd / "meta.json", {"format": FORMAT_VERSION, "status": "planned",
                                       "config_hash": p.config_hash,
                                       "planned": time.strftime("%Y-%m-%dT%H:%M:%S")})
    return out


def orphans(study: Study) -> list[Path]:
    """Run folders whose config no longer matches any point of study.yaml."""
    current = {p.config_hash for p in study.points()}
    return [rd for rd in study.run_dirs()
            if _read_json(rd / "meta.json").get("config_hash") not in current]


def clean(study: Study, include_done: bool = False, dry_run: bool = False) -> list[Path]:
    """Move orphaned runs (failed/planned; done too if include_done) to <study>/_trash/.
    Stage folders that staying runs link to are handed over to one of them first, so no
    link breaks. Nothing is deleted; empty _trash yourself when sure."""
    moved = []
    for rd in orphans(study):
        st = _read_json(rd / "meta.json").get("status")
        if st == "done" and not include_done:
            continue
        moved.append(rd)
    if dry_run or not moved:
        return moved
    _hand_over_linked_stages(study, moved)
    targets = {(rd.resolve(), link.name): link.resolve()
               for rd in moved for link in rd.iterdir() if link.is_symlink()}
    new_place = {}                         # resolved old run folder -> its place in _trash
    for rd in moved:
        dst = study.path / "_trash" / rd.relative_to(study.runs_dir)
        dst.parent.mkdir(parents=True, exist_ok=True)
        old = rd.resolve()
        rd.rename(dst)
        new_place[old] = dst
    for (old_run, name), target in targets.items():   # relative links in the trash, re-aimed
        run = new_place[old_run]
        for old, new in new_place.items():
            if target.is_relative_to(old):
                target = new / target.relative_to(old)
        new_link = run / name
        new_link.unlink()
        new_link.symlink_to(os.path.relpath(target, run), target_is_directory=True)
    return moved


def _hand_over_linked_stages(study: Study, leaving: list[Path]) -> None:
    """Before runs go to _trash: every real stage folder of theirs that a staying run links
    to moves into that run (replacing its symlink); other links to it, in staying and
    leaving runs, are re-pointed. Keeps meta.json's status / linked_from right."""
    leaving_set = {rd.resolve() for rd in leaving}
    links: dict[Path, list[Path]] = {}            # real stage folder -> symlinks to it
    for link in study.runs_dir.glob("*/*/*"):
        if link.is_symlink():
            links.setdefault(link.resolve(), []).append(link)
    for rd in leaving:
        for sdir in sorted(rd.resolve().iterdir()):
            if sdir.is_symlink() or not sdir.is_dir() or sdir not in links:
                continue
            staying = [l for l in links[sdir] if l.parent.resolve() not in leaving_set]
            if not staying:
                continue
            owner = staying[0]
            owner.unlink()
            sdir.rename(owner)
            _set_stage_meta(owner.parent, owner.name, None, study.path)
            for l in [sdir] + [l for l in links[sdir] if l != owner]:
                if l.is_symlink():
                    l.unlink()
                l.symlink_to(os.path.relpath(owner, l.parent), target_is_directory=True)
                _set_stage_meta(l.parent, l.name, owner, study.path)
            links[owner.resolve()] = [l for l in [sdir] + links.pop(sdir) if l != owner]


def _set_stage_meta(run_dir: Path, stage: str, linked_to: Path | None, study_dir: Path) -> None:
    meta = _read_json(run_dir / "meta.json")
    info = (meta.get("stages") or {}).get(stage)
    if info is None:
        return
    if linked_to is None:
        info["status"] = "done"
        info.pop("linked_from", None)
    else:
        info.update(status="linked", linked_from=str(linked_to.relative_to(study_dir)))
    _write_json(run_dir / "meta.json", meta)


# ------------------------------------------------------------------- execute
def run_one(run_dir: Path, pipeline: Pipeline | None = None, *, force: tuple[str, ...] = (),
            cache: dict | None = None, root: Path | None = None, verbose: bool = True,
            fp_memo: dict | None = None) -> str:
    """Execute (or resume) one run folder that contains config.yaml. Returns final status."""
    run_dir = Path(run_dir).resolve()
    study_dir = run_dir.parents[2] if (run_dir.parents[2] / "study.yaml").exists() else None
    if root is None:
        from .project import find_root
        root = find_root(run_dir)
    if pipeline is None:
        purge_project_modules(root)
        pipeline = load_pipeline(OmegaConf.load(study_dir / "study.yaml").pipeline, root)
    if cache is None:
        cache = stage_cache(study_dir) if study_dir else {}

    cfg_dc = OmegaConf.load(run_dir / "config.yaml")
    cfg = to_plain(cfg_dc)
    meta = _read_json(run_dir / "meta.json")
    meta.update(format=FORMAT_VERSION, status="running", started=time.strftime("%Y-%m-%dT%H:%M:%S"),
                env=snapshot(root, pipeline.tools), stages={})
    meta.pop("error", None), meta.pop("failed_stage", None)
    (run_dir / "error.txt").unlink(missing_ok=True)
    _write_json(run_dir / "meta.json", meta)

    def fail(st: Stage, info: dict, tb: str, failed_dir: Path | None) -> str:
        note = f"partial outputs kept in {failed_dir.name}/\n\n" if failed_dir else ""
        (run_dir / "error.txt").write_text(f"stage: {st.name}\n{note}\n{tb}")
        info["status"] = "failed"
        meta["stages"][st.name] = info
        meta.update(status="failed", failed_stage=st.name,
                    error=tb.strip().splitlines()[-1],
                    finished=time.strftime("%Y-%m-%dT%H:%M:%S"))
        if failed_dir:
            meta["failed_dir"] = failed_dir.name
        _write_json(run_dir / "meta.json", meta)
        if verbose:
            print(f"    [{st.name}] FAILED: {meta['error']}  -> {run_dir / 'error.txt'}")
        return "failed"

    meta.pop("failed_dir", None)
    keys: dict[str, str] = {}
    t_run = time.time()
    for st in pipeline.stages:
        info: dict = {}
        try:
            section = stage_section(cfg_dc, st, root)
            fp = stage_fingerprint(st, section, fp_memo)
        except Exception:  # noqa: BLE001
            return fail(st, info, traceback.format_exc(), None)
        key = stage_key(st, cfg, keys, fp)
        keys[st.name] = key
        sdir = run_dir / st.name
        failed_dir = run_dir / f".{st.name}.failed"
        info["key"] = key
        if fp is not None:
            info["fingerprint"] = fp
        done_here = _read_json(sdir / "STAGE.json").get("key") == key
        forced = st.name in force or "all" in force
        if done_here and not forced:
            info["status"] = "linked" if sdir.is_symlink() else "done"
        elif (st.name, key) in cache and not forced and cache[(st.name, key)] != sdir:
            src = cache[(st.name, key)]
            _remove(sdir)
            sdir.symlink_to(os.path.relpath(src, sdir.parent), target_is_directory=True)
            info.update(status="linked", linked_from=str(src.relative_to(study_dir or src.parent)))
        else:
            if verbose:
                print(f"    [{st.name}] running")
            tmp = run_dir / f".{st.name}.tmp"
            _remove(tmp)
            tmp.mkdir()
            # beside the temp folder, not in it: stage functions may require an empty `out`
            log = run_dir / f".{st.name}.log"
            t0 = time.time()
            try:
                inputs = {u: run_dir / u for u in st.upstream}
                with _stage_log(log):
                    summary = st.fn(section, inputs, tmp) or {}
            except Exception:  # noqa: BLE001
                # errors may name files in the temp folder (e.g. a solver log): point them
                # at the folder the outputs are kept in
                tb = traceback.format_exc().replace(str(tmp), str(failed_dir))
                _remove(failed_dir)       # keep the latest failure's logs and partial outputs
                tmp.rename(failed_dir)
                _keep_log(log, failed_dir, tmp, failed_dir)
                return fail(st, info, tb, failed_dir)
            _keep_log(log, tmp, tmp, sdir)
            _write_json(tmp / "summary.json", summary)
            _write_json(tmp / "STAGE.json", {"stage": st.name, "key": key, "version": st.version,
                                             "duration_s": round(time.time() - t0, 3)})
            _remove(sdir)
            tmp.rename(sdir)
            cache[(st.name, key)] = sdir
            info.update(status="done", duration_s=round(time.time() - t0, 3))
        _remove(failed_dir)   # an earlier failure of this stage is resolved
        meta["stages"][st.name] = info

    merged = {}
    for st in pipeline.stages:
        merged.update(_read_json(run_dir / st.name / "summary.json"))
    _write_json(run_dir / "summary.json", merged)
    meta.update(status="done", finished=time.strftime("%Y-%m-%dT%H:%M:%S"),
                duration_s=round(time.time() - t_run, 3))
    _write_json(run_dir / "meta.json", meta)
    return "done"


class _Tee:
    """Writes to a log file and to the original stream (so notebooks still show output)."""

    def __init__(self, stream, log):
        self._stream, self._log = stream, log

    def write(self, s):
        self._log.write(s)
        return self._stream.write(s)

    def flush(self):
        self._log.flush()
        self._stream.flush()

    def __getattr__(self, name):          # isatty, encoding, fileno, ... of the real stream
        return getattr(self._stream, name)


@contextlib.contextmanager
def _stage_log(path: Path):
    """Collect what a stage says into `path`: Python stdout/stderr (also still shown),
    warnings (also re-issued afterwards), and log records of level INFO and up from any logger (e.g. the
    `zeroheliumkit` logger). Output that external programs or C libraries write straight
    to the process's file descriptors isn't captured; solvers keep their own logs."""
    root = logging.getLogger()
    old_level = root.level
    with open(path, "w") as log:
        handler = logging.StreamHandler(log)
        handler.setLevel(logging.INFO)
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s",
                                               "%H:%M:%S"))
        root.addHandler(handler)
        if root.level > logging.INFO:      # e.g. the default WARNING; never raise it
            root.setLevel(logging.INFO)
        caught: list = []
        try:
            with contextlib.redirect_stdout(_Tee(sys.stdout, log)), \
                    contextlib.redirect_stderr(_Tee(sys.stderr, log)), \
                    warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                yield
        finally:
            root.removeHandler(handler)
            root.setLevel(old_level)
            for w in caught:   # into the log, then on to whoever shows warnings outside
                log.write(warnings.formatwarning(w.message, w.category, w.filename, w.lineno))
                warnings.warn_explicit(w.message, w.category, w.filename, w.lineno)


def _keep_log(log: Path, folder: Path, tmp: Path, final: Path) -> None:
    """Put a non-empty stage log into `folder` as stage.log, with paths in the temp folder
    `tmp` rewritten to where it ends up (`final`); drop an empty log."""
    text = log.read_text() if log.exists() else ""
    log.unlink(missing_ok=True)
    if text:
        (folder / "stage.log").write_text(text.replace(str(tmp), str(final)))


def _remove(p: Path) -> None:
    if p.is_symlink() or p.is_file():
        p.unlink()
    elif p.exists():
        shutil.rmtree(p)


def run_study(study: Study, *, group: str | None = None, force: tuple[str, ...] = (),
              dry_run: bool = False, retry_failed: bool = True):
    purge_project_modules(study.root)   # run edited project code, not cached modules
    pl_ = study.pipeline
    planned = plan(study, dry_run=dry_run, group=group)
    fp_memo: dict = {}
    n_stale = 0
    if not force:   # finished runs whose code (fingerprint) or stage version changed
        for p in planned:
            if p["status"] == "done" and stale_stages(p["run_dir"], pl_, study.root, fp_memo):
                p["status"] = "stale"
                n_stale += 1
    todo = [p for p in planned
            if force or p["status"] in ("new", "planned", "running", "stale")
            or (retry_failed and p["status"] == "failed")]
    n_orph = len(orphans(study))
    print(f"{study.name}: {len(planned)} points, {len(todo)} to run"
          + (f" ({n_stale} stale: fingerprinted code or a stage version changed)" if n_stale else "")
          + (f"  ({n_orph} orphaned runs not in study.yaml; see `simflow clean`)" if n_orph else ""))
    if dry_run:
        for p in planned:
            print(f"  {p['status']:>8}  {p['group']}/{p['label']}")
        return None
    append_environment_txt(study.path, snapshot(study.root, pl_.tools))
    cache = stage_cache(study.path)
    for i, p in enumerate(todo, 1):
        print(f"[{i}/{len(todo)}] {p['group']}/{p['label']}")
        run_one(p["run_dir"], pl_, force=force, cache=cache, root=study.root, fp_memo=fp_memo)
    from .index import build_study_index, build_studies_index
    df = build_study_index(study)
    build_studies_index(study.root)
    counts = df.group_by("status").len().sort("status").rows()
    print("status:", dict(counts))
    return df


# --------------------------------------------------------------- prototyping
def prototype(study: Study, name: str = "proto", group: str | None = None,
              overrides: dict | None = None, force: tuple[str, ...] = ()) -> Path:
    """Run one config into <study>/_scratch/<name>/ (gitignored). Re-running with only
    solver changes reuses geometry/mesh in that folder. Returns the folder."""
    purge_project_modules(study.root)   # notebooks: pick up edits to pipelines/components
    cfg = study.compose_group(group, overrides)
    rd = study.path / "_scratch" / name
    rd.mkdir(parents=True, exist_ok=True)
    OmegaConf.save(cfg, rd / "config.yaml")
    if not (rd / "meta.json").exists():
        _write_json(rd / "meta.json", {"status": "planned"})
    run_one(rd, study.pipeline, force=force, cache={}, root=study.root)
    return rd
