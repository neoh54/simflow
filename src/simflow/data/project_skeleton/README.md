# {{project}} — simulations

simflow project created {{created}}. Study IDs: `{{prefix}}001`, `{{prefix}}002`, …
The engine (`simflow`) is installed once in your env; this folder is never installed.

```bash
simflow types                                   # available study types
simflow new eigenmode_sweep "resonator gap vs length" --tags resonator
simflow run {{prefix}}001 --dry-run && simflow run {{prefix}}001
simflow status {{prefix}}001
simflow list                                    # this project · `simflow list --all` every project
```

## What's here

```
simflow.toml           project settings (name, ID prefix, code_paths, runs_root, SLURM)
environment.yml        the env this project expects (can be shared with other projects)
CONVENTIONS.md         units, layers, naming — read before writing configs
pipelines/             project glue: which stages, in which order (study.yaml -> pipelines.eigen:EIGENMODE)
  eigen.py               pipeline definitions
  common.py              stage functions (move reusable ones to your shared library)
templates/
  configs/             presets: geometry/ mesh/ solver/
  study_types/         project-specific study types (override user / built-in ones)
assets/                read-only shared inputs
studies/               one folder per study (README, study.yaml, notebooks, runs/, …) + INDEX.md
notebooks/             cross-study comparisons
sandbox/               exploration that isn't a study yet
tests/                 regression: a small known case through the real pipeline
```

## Where code goes

| it's… | put it in |
|---|---|
| generic run/caching/indexing logic | `simflow` (engine repo) |
| a stage several projects use (ZHK geometry export, gmsh meshing, Palace runner) | your shared library, e.g. `zeroheliumkit.sim` |
| a stage or tweak only this project needs | `pipelines/` here |
| parameter values | `templates/configs/` (presets) and `study.yaml` (per study) |
