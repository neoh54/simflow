# simflow

Study-first workflow for staged FEM simulations (geometry → mesh → Palace / FreeFEM++):
sweeps, logical groups, per-run provenance, step caching, Polars/Parquet indexes.

**Install it once. Projects are plain folders that are found, never installed.**

```bash
conda activate zhk
git clone <your-remote>/simflow ~/code/simflow        # or unzip
conda install -c conda-forge omegaconf polars pyyaml packaging
python -m pip install -e ~/code/simflow --no-deps     # editable: `git pull` = upgrade
simflow --version
```

## Three layers

| layer | what | where | installed |
|---|---|---|---|
| engine | planning, running, caching, indexes, CLI | this repo | once |
| shared physics | reusable stages (ZHK geometry, gmsh, Palace/FreeFEM runners, parsers) | e.g. `zeroheliumkit.sim` | once (already in your env) |
| project | `simflow.toml`, `pipelines/`, presets, studies | inside each Project folder | never |

## New project

```bash
cd ~/Projects/ChargeQubit
simflow init sim --prefix CQ-S        # -> ChargeQubit/sim/, registered in ~/.config/simflow/projects.toml
cd sim
simflow new eigenmode_sweep "resonator gap vs length"
simflow run CQ-S001                   # or just S001 / 001 inside this project
simflow list --all                    # studies of every project
```

Inside a project, `simflow.toml` has `code_paths = ["."]`, so study.yaml refers to project
code as `pipeline: pipelines.eigen:EIGENMODE`. Different projects can each have their own
`pipelines` package; simflow switches between them cleanly, even in one notebook session.

## Lookup chains

Study types (`simflow types` shows where each comes from), first match wins:
1. `<project>/templates/study_types/`  — project-specific
2. `~/.config/simflow/study_types/`     — your personal standard types
3. built-in (`src/simflow/data/study_types/`)

`SIMFLOW_HOME` overrides `~/.config/simflow`.

## Safety with one shared engine

- Run folders are plain YAML/JSON (+ generated Parquet): readable without simflow.
- Each run's `meta.json` records `format` (run-layout version), simflow version, the git
  commit of editable source trees (`simflow`, `zeroheliumkit`), conda env, project git
  commit, tool versions, host, timings.
- `requires = "simflow>=0.3,<0.4"` in a project's `simflow.toml` warns on mismatch.
- Tag engine releases (`git tag v0.3.0`) so an old project can pin
  (`pip install -e .` at that tag in a separate env) if it ever needs to.

## Repo layout

```
src/simflow/
  cli.py        commands
  project.py    project discovery, code_paths activation, user config, registry, type chain
  study.py      Study / Stage / Pipeline, study.yaml expansion
  runner.py     plan, run_one (atomic stages, cross-run linking), run_study, prototype, clean
  index.py      runs.parquet, studies index/INDEX.md, all_runs, all_studies
  env.py        provenance (git, sources, tools, packages, conda env)
  scaffold.py   simflow init / simflow new
  slurm.py      array jobs for pending runs
  data/
    study_types/        built-in types (eigenmode_sweep, mesh_convergence)
    project_skeleton/   what `simflow init` creates
tests/test_engine.py    two projects from one install, lifecycle, orphans, isolation
```

Run the tests with `python -m pytest -q tests`.
