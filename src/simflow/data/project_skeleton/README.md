# {{project}} — designs, tapeouts and simulations

simflow project created {{created}}. Records: studies `{{prefix}}001`, …; designs and
tapeouts with their own prefixes (`simflow.toml`, `[ids]`); short IDs (`S001`, `D001`,
`1`) work in every command. The engine (`simflow`) and ZeroHeliumKit are installed once in
your env; **this folder is never installed** (no `pip install`), simflow puts it on
`sys.path` when it runs. Keep it in git: releases need a clean, committed tree.

```bash
# simulations
simflow types                                   # available study types
simflow new capacitance_sweep "trap radius" --tags trap
simflow run S001 --dry-run && simflow run S001
simflow status S001
# designs (D001 is the example trap) and tapeouts
simflow design build D001                       # GDS + previews of every variant
simflow tapeout new "first run" && simflow tapeout check T001 && simflow tapeout build T001
simflow tapeout release T001 --note "..."       # after committing; then commit release/
simflow list [--kind design|tapeout] [--all]    # this project · every project
```

`toy_sweep` runs anywhere in a second (fake physics) and is the quickest way to learn
the study workflow.

## What's here

```
simflow.toml           project settings (name, ID prefixes, code_paths, data_root, SLURM,
                       layout backend and default process)
environment.yml        the env this project expects (can be shared with other projects)
CONVENTIONS.md         units, layers, naming — read before writing configs
pipelines/             which stages, in which order (study.yaml -> pipelines.zhk:ELECTROSTATIC)
  zhk.py                 ELECTROSTATIC (FreeFEM) and EIGENMODE (Palace), from zeroheliumkit.sim
  toy.py                 fake physics, for learning and tests
designs/               design records: <ID>_<date>_<slug>/ with design.py (build(**params)),
                       variants.yaml, design.ipynb, build/ (GDS + previews) + INDEX.md
tapeouts/              tapeout records: <ID>_<date>_<slug>/ with tapeout.yaml (dies: frame +
                       placements), dies.py (frame builders), build/ (GDS + previews) + INDEX.md
components/            project-specific reusable cells, imported by designs
templates/
  configs/             presets per config section: design/ mesh/ freefem/ palace/ toy/
  study_types/         project-specific study types (override user / built-in ones)
assets/                read-only shared inputs; processes/<name>.yaml: a fab's GDS layers and rules
studies/               one folder per study (README, study.yaml, notebooks, runs/, …) + INDEX.md
notebooks/             cross-study comparisons
sandbox/               exploration that isn't a study yet
tests/                 regression: small known cases through the real pipelines
```

## Where code goes

| it's… | put it in |
|---|---|
| generic run/caching/indexing logic | `simflow` (engine repo) |
| a stage several projects use (meshing, FreeFEM/Palace runners, parsers) | ZeroHeliumKit (`zeroheliumkit.sim`) |
| a design | `simflow design new "title"` → `designs/<ID>_…/design.py` |
| a structural change to a design | `simflow design fork <ID> "title"` (a new ID, `parent` set) |
| a fab's layer numbers and rules | `assets/processes/<name>.yaml` |
| dies for a fab run | `simflow tapeout new "title"` → `tapeouts/<ID>_…/tapeout.yaml` |
| what goes to the fab | `simflow tapeout release <ID> --note "..."` → `fab/` (package) + `release/` (in git) |
| a change to a released tapeout | `simflow tapeout fork <ID> "title"` (a released one never changes) |
| simulate a design / what was fabricated | `design: {ref: D007:wide_gap}` / `design: {ref: T003-A/q1}` in a preset or study |
| a die frame several tapeouts use | `components/` (builder `"components.frames:frame_std"`) |
| a cell several designs of this project use | `components/` |
| a stage or tweak only this project needs | `pipelines/` here |
| parameter values | `templates/configs/` (presets) and `study.yaml` (per study) |

Edits to `designs/`, `components/` and `pipelines/` are picked up automatically: the
design stage is fingerprinted from its source files (and what they import from this
project), so changed code reruns the affected runs, and notebooks reload edited modules on
the next `prototype` / `run_study` call.
