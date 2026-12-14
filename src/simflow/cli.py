"""simflow command line.

Projects
  simflow init [DIR] --name ChargeQubit --prefix CQ-S   # new project skeleton (default DIR: .)
  simflow register [DIR]                               # add an existing project to the list
  simflow projects                                     # list known projects

Designs
  simflow design new "charge qubit v3" [--tags a,b]
  simflow design fork D005 "charge qubit v4"     # copies design.py + variants.yaml, sets parent
  simflow design build D007 [variant ...] [--process fabx_nb2026] [--no-preview]
  simflow design used-in D007                    # its placements in released tapeouts
  simflow processes                              # assets/processes/*.yaml, validated

Tapeouts
  simflow tapeout new "fab run 12" [--process fabx_nb2026] [--tags a,b]
  simflow tapeout check T003 [die ...]           # every problem, nothing written
  simflow tapeout build T003 [die ...] [--process ...] [--no-preview]
  simflow tapeout release T003 --note "submitted to FabX, run 12"   # clean git tree needed
  simflow tapeout fork T003 "fab run 13"         # a new draft from a (released) tapeout
  simflow verify T003 [--rebuild]                # checksums; --rebuild: from release/source

Studies (run anywhere inside a project)
  simflow types                                  # study types: project > user > built-in
  simflow new eigenmode_sweep "resonator gap vs length" --tags resonator,gap
  simflow list [--kind design|tapeout] [--all]   # this project's studies (--all: every project)
  simflow plan   S012
  simflow run    S012 [--group A_x] [--force solve] [--dry-run]
  simflow run-one <run_dir>                      # used by SLURM array tasks
  simflow status S012
  simflow index  [S012]                          # no ID: every study, then every kind's INDEX.md
  simflow slurm  S012
  simflow clean  S012 [--include-done] [--dry-run]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import polars as pl

from . import __version__
from .index import all_records, build_index, build_indexes, build_studies_index, build_study_index
from .project import find_root, list_study_types, register_project, registered_projects
from .runner import plan, run_one, run_study
from .scaffold import init_project, new_study
from .study import Study


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="simflow", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=f"simflow {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init", help="create a project skeleton")
    p.add_argument("dir", nargs="?", default=".")
    p.add_argument("--name", help="project name (default: parent folder name if DIR is 'sim')")
    p.add_argument("--prefix", default="S", help="study ID prefix, e.g. CQ-S -> CQ-S001")
    p.add_argument("--no-register", action="store_true")

    p = sub.add_parser("register", help="add an existing project to ~/.config/simflow/projects.toml")
    p.add_argument("dir", nargs="?", default=".")
    sub.add_parser("projects", help="list known projects")

    sub.add_parser("types", help="list study types and where they come from")
    p = sub.add_parser("new", help="create a study from a study type")
    p.add_argument("type")
    p.add_argument("title")
    p.add_argument("--tags", default="")

    p = sub.add_parser("design", help="design records: new, fork, build, used-in")
    dsub = p.add_subparsers(dest="design_cmd", required=True)
    q = dsub.add_parser("new")
    q.add_argument("title")
    q.add_argument("--tags", default="")
    q = dsub.add_parser("fork")
    q.add_argument("design")
    q.add_argument("title")
    q.add_argument("--tags", default="")
    q = dsub.add_parser("used-in", help="released tapeout placements of a design")
    q.add_argument("design")
    q = dsub.add_parser("build")
    q.add_argument("design")
    q.add_argument("variants", nargs="*")
    q.add_argument("--process")
    q.add_argument("--no-preview", action="store_true")
    sub.add_parser("processes", help="list and validate assets/processes/*.yaml")

    p = sub.add_parser("tapeout", help="tapeout records: new, check, build, release, fork")
    tsub = p.add_subparsers(dest="tapeout_cmd", required=True)
    q = tsub.add_parser("new")
    q.add_argument("title")
    q.add_argument("--process", default="")
    q.add_argument("--tags", default="")
    q = tsub.add_parser("release")
    q.add_argument("tapeout")
    q.add_argument("--note", default="")
    q = tsub.add_parser("fork")
    q.add_argument("tapeout")
    q.add_argument("title")
    q.add_argument("--tags", default="")
    p = sub.add_parser("verify", help="check a released tapeout's files (and --rebuild it)")
    p.add_argument("tapeout")
    p.add_argument("--rebuild", action="store_true")
    for name in ("check", "build"):
        q = tsub.add_parser(name)
        q.add_argument("tapeout")
        q.add_argument("dies", nargs="*")
        q.add_argument("--process")
        if name == "build":
            q.add_argument("--no-preview", action="store_true")

    p = sub.add_parser("list", help="list studies, designs or tapeouts")
    p.add_argument("--kind", default="study", choices=["study", "design", "tapeout"])
    p.add_argument("--all", action="store_true", help="all registered projects")

    for name in ("plan", "status", "slurm"):
        sub.add_parser(name).add_argument("study")

    p = sub.add_parser("run")
    p.add_argument("study")
    p.add_argument("--group")
    p.add_argument("--force", nargs="*", default=[], help="stage names or 'all'")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--no-retry-failed", action="store_true")

    p = sub.add_parser("run-one")
    p.add_argument("run_dir")
    p.add_argument("--force", nargs="*", default=[])

    p = sub.add_parser("index")
    p.add_argument("study", nargs="?")

    p = sub.add_parser("clean", help="move runs no longer in study.yaml to _trash/")
    p.add_argument("study")
    p.add_argument("--include-done", action="store_true")
    p.add_argument("--dry-run", action="store_true")

    a = ap.parse_args(argv)
    pl.Config.set_tbl_rows(60)
    pl.Config.set_tbl_cols(12)
    pl.Config.set_fmt_str_lengths(45)

    if a.cmd == "init":
        target = Path(a.dir).resolve()
        name = a.name or (target.parent.name if target.name in ("sim", "simulations") else target.name)
        root = init_project(target, name, a.prefix, register=not a.no_register)
        print(f"project '{name}' created in {root}\n  next: edit pipelines/, templates/configs/, "
              f"CONVENTIONS.md, then `simflow new <type> \"<title>\"`")
    elif a.cmd == "register":
        print("registered", register_project(find_root(a.dir)))
    elif a.cmd == "projects":
        for name, root in registered_projects().items():
            flag = "" if (root / "simflow.toml").exists() else "   (missing!)"
            print(f"  {name:25s} {root}{flag}")
    elif a.cmd == "types":
        try:
            root = find_root()
        except FileNotFoundError:
            root = None
        for name, origin in list_study_types(root):
            print(f"  {name:25s} ({origin})")
    elif a.cmd == "new":
        root = find_root()
        f = new_study(root, a.type, a.title, [t for t in a.tags.split(",") if t])
        build_studies_index(root)
        sid = f.name.split("_")[0]
        print(f"created {f.relative_to(root)}\n  next: edit README.md and study.yaml, "
              f"prototype in configure.ipynb, then `simflow run {sid}`")
    elif a.cmd == "design":
        from .design import Design, fork_design, new_design
        root = find_root()
        tags = [t for t in getattr(a, "tags", "").split(",") if t]
        if a.design_cmd == "used-in":
            from .release import used_by
            d = Design.open(a.design, root)
            uses = used_by(root, d.id)
            for u in uses:
                print(f"  {u['ref']:24s} {d.id}:{u['variant']}  {u['params']}")
            if not uses:
                print(f"{d.id} is in no released tapeout")
            return 0
        if a.design_cmd in ("new", "fork"):
            d = (new_design(root, a.title, tags) if a.design_cmd == "new"
                 else fork_design(root, a.design, a.title, tags))
            build_index(root, "design")
            print(f"created {d.path.relative_to(root)}"
                  + (f" (from {d.meta.get('parent')})" if a.design_cmd == "fork" else "")
                  + f"\n  next: edit design.py and variants.yaml, then `simflow design build {d.id}`")
        else:
            d = Design.open(a.design, root)
            rec = d.build(a.variants or None, a.process, preview=not a.no_preview)
            print(f"{d.id}: built with process {rec['process']['name']} -> {d.build_dir}")
            for v, e in rec["variants"].items():
                if not a.variants or v in a.variants:
                    n = len(e.get("violations") or [])
                    print(f"  {v:20s} {e['gds']}  sha256 {e['sha256'][:12]}"
                          + (f"  {n} rule violation(s), see build.yaml" if n else ""))
    elif a.cmd == "tapeout":
        from .tapeout import Tapeout, TapeoutError, new_tapeout
        root = find_root()
        if a.tapeout_cmd == "new":
            t = new_tapeout(root, a.title, [x for x in a.tags.split(",") if x], a.process)
            build_index(root, "tapeout")
            print(f"created {t.path.relative_to(root)}\n  next: edit tapeout.yaml and dies.py, "
                  f"then `simflow tapeout check {t.id}`")
            return 0
        if a.tapeout_cmd == "fork":
            from .tapeout import fork_tapeout
            t = fork_tapeout(root, a.tapeout, a.title, [x for x in a.tags.split(",") if x])
            build_index(root, "tapeout")
            print(f"created {t.path.relative_to(root)} (from {t.meta.get('parent')})")
            return 0
        t = Tapeout.open(a.tapeout, root)
        if a.tapeout_cmd == "release":
            from .release import ReleaseError, release
            try:
                m = release(t, a.note)
            except ReleaseError as e:
                print(e)
                return 1
            build_index(root, "tapeout")
            rel = t.path.relative_to(root)
            print(f"{t.id} released ({m['released']}), project commit {m['git_commit'][:10]}")
            print(f"  fab package: {(t.path / 'fab').resolve()}")
            for name in m["fab_package"]["files"]:
                print(f"    {name}")
            print(f"  now commit the release record:\n    git add {rel} && "
                  f"git commit -m \"Release {t.id}\"")
            return 0
        if a.tapeout_cmd == "check":
            problems = t.check(a.dies or None, a.process)
            print(f"{t.id}: " + ("fine" if not problems else f"{len(problems)} problem(s)"))
            for m in problems:
                print(f"  - {m}")
            return 1 if problems else 0
        try:
            rec = t.build(a.dies or None, a.process, preview=not a.no_preview)
        except TapeoutError as e:
            print(e)
            return 1
        print(f"{t.id}: built with process {rec['process']['name']} -> {t.build_dir}")
        for d, e in rec["dies"].items():
            if not a.dies or d in a.dies:
                print(f"  {d:6s} {e['gds']:10s} top cell {e['top_cell']}, "
                      f"{len(e['placements'])} placement(s), sha256 {e['sha256'][:12]}")
    elif a.cmd == "verify":
        from .release import ReleaseError, verify
        from .tapeout import Tapeout
        t = Tapeout.open(a.tapeout, find_root())
        try:
            r = verify(t, rebuild=a.rebuild)
        except ReleaseError as e:
            print(e)
            return 1
        print(f"{t.id}: " + ("OK" if r["ok"] else f"{len(r['problems'])} problem(s)")
              + (" (rebuilt from release/source)" if a.rebuild and r["ok"] else ""))
        for m in r["problems"]:
            print(f"  - {m}")
        for m in r["notes"]:
            print(f"  note: {m}")
        return 0 if r["ok"] else 1
    elif a.cmd == "processes":
        from .layout import design_settings, load_process, process_names
        root = find_root()
        names = process_names(root)
        default = design_settings(root)["default_process"]
        bad = 0
        for n in names:
            try:
                p = load_process(root, n)
                print(f"  {n:20s} {p.fab or '-':12s} {len(p.layers)} layers"
                      + ("   (default)" if n == default else ""))
            except ValueError as e:
                bad += 1
                print(f"  {n:20s} INVALID: {e}")
        if not names:
            print("no processes in assets/processes/")
        return 1 if bad else 0
    elif a.cmd == "list":
        df = all_records(a.kind) if a.all else build_index(find_root(), a.kind)
        cols = (["project"] if a.all else []) + ["id", "title"] + {
            "study": ["type", "status", "n_done", "n_runs"],
            "design": ["status", "parent", "variants"],
            "tapeout": ["status", "process", "fab"]}[a.kind]
        print(df.select([c for c in cols if c in df.columns]) if len(df)
              else f"no {a.kind if a.kind != 'study' else 'studie'}s")
    elif a.cmd == "plan":
        for r in plan(Study.open(a.study)):
            print(f"  {r['status']:>8}  {r['group']}/{r['label']}")
    elif a.cmd == "run":
        run_study(Study.open(a.study), group=a.group, force=tuple(a.force),
                  dry_run=a.dry_run, retry_failed=not a.no_retry_failed)
    elif a.cmd == "run-one":
        return 0 if run_one(a.run_dir, force=tuple(a.force)) == "done" else 1
    elif a.cmd == "status":
        df = build_study_index(Study.open(a.study))
        print(df.group_by("group", "status", "current").len().sort("group", "status"))
        if "error" in df.columns:
            bad = df.filter(pl.col("status") == "failed")
            if len(bad):
                print(bad.select("run", "current", "failed_stage", "error"))
    elif a.cmd == "index":
        root = find_root()
        if a.study:
            print(build_study_index(Study.open(a.study)))
        else:
            from .project import studies_dir
            for d in sorted(studies_dir(root).glob("*/study.yaml")):
                build_study_index(Study(d.parent))
            for kind, df in build_indexes(root).items():
                if len(df):
                    print(f"{kind}: {len(df)} record(s)")
            return 0
        print(build_studies_index(root))
    elif a.cmd == "clean":
        from .runner import clean
        st = Study.open(a.study)
        moved = clean(st, include_done=a.include_done, dry_run=a.dry_run)
        for rd in moved:
            print(("would move " if a.dry_run else "moved ") + str(rd.relative_to(st.path)))
        if not a.dry_run:
            build_study_index(st)
            build_studies_index(st.root)
    elif a.cmd == "slurm":
        from .slurm import write_slurm
        sh, n = write_slurm(Study.open(a.study))
        print(f"{n} runs -> {sh}\n  submit with: sbatch {sh}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
