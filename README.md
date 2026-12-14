# simflow

Records for a chip research project, in plain folders and git:

- **studies**: simulation questions, swept over parameters (design → mesh → solve), with
  per-run provenance, cached stages and Parquet indexes
- **designs**: parametric chip designs with named variants and forks
- **tapeouts**: dies built from design variants, checked, released as a fab package, and
  verifiable later

The physics and geometry come from [ZeroHeliumKit](https://github.com/eeroqlab/zeroheliumkit)
(`zeroheliumkit.sim`); simflow keeps the records, IDs and files.

**Install it once. Projects are plain folders that are found, never installed.**

Full documentation, with tutorials, a cookbook and the API: [docs/docs.md](docs/docs.md).

```bash
conda activate fem
git clone <your-remote>/simflow ~/code/simflow
conda install -c conda-forge omegaconf polars pyyaml packaging
python -m pip install -e ~/code/simflow --no-deps     # editable: `git pull` = upgrade
simflow --version
```

## A project

```bash
cd ~/Projects/ChargeQubit
simflow init sim --prefix CQ-S        # -> ChargeQubit/sim/, registered in ~/.config/simflow
cd sim && git init && git add -A && git commit -m "simflow project"
```

`simflow.toml` holds the settings: ID prefixes (`CQ-S` gives studies `CQ-S001`, designs
`CQ-D001`, tapeouts `CQ-T001`), `code_paths`, `data_root` (a big disk for run data and GDS
files, symlinked into the records), the layout backend and default process, SLURM
defaults. The skeleton comes with an example design (`CQ-D001`, a trap electrode), an
example process (`assets/processes/example.yaml`) and ZHK pipelines.

Every record is a folder `<kind>/<ID>_<YYYY-MM>_<slug>/` with a `README.md` (YAML
front-matter + notes), listed in `<kind>/INDEX.md`. IDs are never reused and can be
shortened: `CQ-S012`, `S012` and `12` all work.

```bash
simflow list [--kind design|tapeout] [--all]   # --all: every registered project
```

## Studies

```bash
simflow types                                   # capacitance_sweep, mesh_convergence, ...
simflow new capacitance_sweep "trap radius"     # -> studies/CQ-S001_.../
simflow run S001                                # or simflow slurm S001 + sbatch
simflow status S001
```

- `study.yaml` names a pipeline (`pipelines.zhk:ELECTROSTATIC`), presets per config section
  (`templates/configs/`), overrides and groups of sweeps. `configure.ipynb` prototypes
  single points; `analysis.ipynb` reads `study.runs()` (Polars).
- Each run is a self-contained folder: full config, `meta.json` (status, timings, git
  commits, tool versions), one folder per stage with its outputs and a `stage.log`.
- Identical stages are reused within a study. Editing code a stage depends on (a design,
  a component it imports) reruns exactly the affected runs; a failed stage keeps its logs
  in `<run>/.<stage>.failed/`.
- Configs refer to designs by ID, or to exactly what was fabricated:
  ```yaml
  design: {ref: "D001:wide_gap"}        # current code + that variant's params
  design: {ref: D001, params: {radius: 2.5}}
  design: {ref: T001-A/t1}              # a released placement: frozen code, never reruns
  ```

## Designs

```bash
simflow design new "charge qubit v3"            # -> designs/CQ-D002_.../
simflow design build D002                        # build/<variant>.gds + .png + build.yaml
simflow design fork D002 "charge qubit v4"      # a new ID with parent: CQ-D002
simflow design used-in D002                     # its placements in released tapeouts
```

- `design.py`: `build(**params)`, pure, using logical layer names (`top`, `wafer`).
  Shared pieces go in `components/`. Iterate in `design.ipynb`, settle into `design.py`.
- `variants.yaml`: named parameter sets; `base:` inherits another variant.
- GDS layer numbers come from a **process** (`assets/processes/<name>.yaml`: layers,
  light rules, what the fab wants delivered). `simflow processes` validates them.

## Tapeouts

```bash
simflow tapeout new "fab run 12"                # -> tapeouts/CQ-T001_.../
simflow tapeout check T001                       # every problem of every die
simflow tapeout build T001                       # build/<die>.gds + labeled .png
simflow tapeout release T001 --note "submitted to FabX, run 12"
simflow verify T001 [--rebuild]
simflow tapeout fork T001 "fab run 13"
```

- `tapeout.yaml`: the process and the dies; each die a frame (`dies.py`) and placements
  (`{design, variant, anchor, at, rot, mirror}`: the design's anchor lands on `at`).
- `check` reports unknown designs or variants, missing anchors, placements outside the
  frame's usable area or overlapping, layers missing from the process, rule violations
  and cell names the fab won't accept, all at once.
- `release` needs a clean, committed project. It writes the **fab package** to `fab/` (GDS
  per die, die list, layer map, previews; read-only, not in git) and `release/` (frozen
  source, `manifest.yaml` with checksums, `env.lock`; commit it). A released tapeout never
  changes: fork it.
- `verify` checks the checksums; `--rebuild` rebuilds every die from `release/source/`
  alone and compares.

## Engine and project

| layer | what | where | installed |
|---|---|---|---|
| engine | records, IDs, runs, caching, indexes, release, CLI | this repo | once |
| physics + layout | stages and the layout backend | `zeroheliumkit.sim` | once |
| project | settings, pipelines, components, presets, processes, records | each Project folder | never |

- Study types and design/tapeout templates are looked up in the project (`templates/`),
  then your own (`~/.config/simflow/`, or `SIMFLOW_HOME`), then the built-in ones.
  `simflow types` shows where each study type comes from.
- `requires = "simflow>=0.5,<0.6"` in `simflow.toml` warns on an engine mismatch. Tag
  engine releases so an old project can pin one.
- Everything simflow writes is plain YAML, JSON, CSV, GDS or Parquet, readable without it.

## Repo layout

```
src/simflow/
  cli.py       commands               project.py  settings, activation, data_root, registry
  records.py   IDs, references        config.py   presets, overrides, sweeps, hashes
  study.py     Study, Stage, Pipeline runner.py   plan, run, cache, stale runs, logs, clean
  refs.py      design refs in configs index.py    Parquet + INDEX.md per kind
  layout.py    backend, processes     design.py   design records
  tapeout.py   tapeouts, checks       release.py  release, verify, used-in
  env.py       provenance             scaffold.py init, new
  slurm.py     array jobs
  data/        study_types/, record_types/, project_skeleton/
tests/         python -m pytest -q    (ZHK / FreeFEM / git tests skip when missing)
```
