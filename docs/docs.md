# simflow documentation

Version 0.5.0.

1. [Introduction](#1-introduction)
2. [Installation](#2-installation)
3. [Quickstart](#3-quickstart)
4. [Tutorials](#4-tutorials)
   1. [Your first study (toy physics)](#41-your-first-study-toy-physics)
   2. [Writing your own stages and pipeline](#42-writing-your-own-stages-and-pipeline)
   3. [A capacitance study with ZeroHeliumKit](#43-a-capacitance-study-with-zeroheliumkit)
   4. [From notebook to design record](#44-from-notebook-to-design-record)
   5. [A tapeout, from dies to fab package](#45-a-tapeout-from-dies-to-fab-package)
   6. [Simulating what was fabricated](#46-simulating-what-was-fabricated)
5. [Cookbook](#5-cookbook)
6. [Reference](#6-reference): files, CLI, Python API
7. [Troubleshooting](#7-troubleshooting)

---

## 1. Introduction

simflow keeps the records of a chip research project in plain folders under git:

| record | answers | folder | ID |
|---|---|---|---|
| **study** | one simulation question, run over a sweep of parameters | `studies/CQ-S012_2026-12_trap-radius/` | `CQ-S012` |
| **design** | one parametric chip design and its named variants | `designs/CQ-D007_2026-12_charge-qubit-v3/` | `CQ-D007` |
| **tapeout** | the dies sent to a fab in one run | `tapeouts/CQ-T003_2026-12_fab-run-12/` | `CQ-T003` |

What you get:

- **Studies are organized by question, not by date or hash.** Every run is a
  self-contained folder: full config, provenance, one sub-folder per stage.
- **Cheap iteration.** Stages already computed with the same inputs are reused. Edit the
  design code, and exactly the affected runs rerun; edit the solver settings, and only the
  solve reruns.
- **Designs have IDs, variants and parents.** `CQ-D007:wide_gap` means the same thing in
  a study, a tapeout and a notebook.
- **Tapeouts record exactly what went to the fab.** A release freezes the source, writes
  checksums, and can be rebuilt and compared years later.
- **Results are tables.** Every study has a Polars/Parquet index of its runs; every kind
  has an `INDEX.md`.

simflow is the bookkeeping engine. The physics and the geometry live elsewhere:

| layer | what | where | installed |
|---|---|---|---|
| engine | records, IDs, runs, caching, indexes, release, CLI | `simflow` | once per env |
| physics + layout | stage functions and the layout backend | ZeroHeliumKit (`zeroheliumkit.sim`) | once per env |
| project | settings, pipelines, components, presets, processes, records | your Project folder | **never** |

A project is just a folder with a `simflow.toml`. simflow puts it on `sys.path` when it
runs, so there is nothing to `pip install` per project, and two projects with a
`pipelines` package of their own work side by side, even in one notebook.

simflow is not a general workflow engine, an experiment tracker, a layout editor or a DRC
tool. It has no database and no GUI: everything is YAML, JSON, CSV, GDS and Parquet that
you can read without it.

---

## 2. Installation

Requirements: Python ≥ 3.11, `omegaconf`, `polars`, `pyyaml`, `packaging`. For real
simulations and layouts: ZeroHeliumKit with gmsh and FreeFem++ (or Palace). For tapeout
checks: `shapely` (it comes with ZeroHeliumKit).

```bash
conda activate fem                                   # your simulation env
git clone git@github.com:neoh54/simflow.git ~/code/simflow
conda install -c conda-forge omegaconf polars pyyaml packaging
python -m pip install -e ~/code/simflow --no-deps   # editable: `git pull` upgrades it
simflow --version
```

`--no-deps` keeps pip from replacing conda packages. The install is editable, so every
run records simflow's git commit.

Check that the physics side is there:

```bash
python -c "import zeroheliumkit.sim, shapely; print('ok')"
which gmsh FreeFem++
```

Optional settings:

- `SIMFLOW_HOME` moves your personal folder (default `~/.config/simflow`): the project
  registry `projects.toml`, your own study types and record templates.
- On a SLURM cluster, install simflow the same way into the cluster's env.

To upgrade: `cd ~/code/simflow && git pull`. A project's `requires = "simflow>=0.5,<0.6"`
warns when the installed engine is outside that range.

---

## 3. Quickstart

Five minutes, no solver needed.

```bash
mkdir -p ~/Projects/ChargeQubit && cd ~/Projects/ChargeQubit
simflow init sim --prefix CQ-S          # creates ChargeQubit/sim and registers it
cd sim
git init && git add -A && git commit -m "simflow project"

simflow new toy_sweep "resonator length"     # -> studies/CQ-S001_<date>_resonator-length/
simflow run S001
simflow status S001
```

```
CQ-S001_2026-12_resonator-length: 3 points, 3 to run
[1/3] A_baseline/r001_L2000
    [geometry] running
    [mesh] running
    [solve] running
[2/3] A_baseline/r002_L3000
...
status: {'done': 3}
```

Look at the results in Python:

```python
from simflow import Study
s = Study.open("S001")                  # run inside the project folder
s.runs().select("run", "geometry.length", "res.f0_GHz")
```

With ZeroHeliumKit and FreeFem++ installed, the same takes a real design:

```bash
simflow new capacitance_sweep "trap radius"   # CQ-S002: capacitance vs trap radius
simflow run S002
simflow design build D001                      # GDS + preview of the example design
```

`simflow list`, `simflow list --kind design` and `simflow list --kind tapeout` show the
records; `simflow --help` lists every command.

---

## 4. Tutorials

All tutorials use a project made with `simflow init sim --prefix CQ-S`, so IDs are
`CQ-S…`, `CQ-D…`, `CQ-T…`. Short forms work everywhere: `CQ-S001`, `S001` and `1` are
the same study.

### 4.1 Your first study (toy physics)

`toy_sweep` uses `pipelines/toy.py`: three fake stages (geometry → mesh → solve) that run
in milliseconds. It is the fastest way to learn how studies behave.

```bash
simflow new toy_sweep "resonator length" --tags demo
```

This creates:

```
studies/CQ-S001_2026-12_resonator-length/
├── README.md          # front-matter (id, title, type, status, tags) + your notes
├── study.yaml         # what to run
├── configure.ipynb    # try single points before running the sweep
└── analysis.ipynb     # read and plot results
```

**Write the question first.** Open `README.md` and fill in *Question* and *Setup*. The
README is the study's description; `study.yaml` is only its definition.

**The definition.** `study.yaml`:

```yaml
pipeline: pipelines.toy:TOY            # the stages, from this project's pipelines/

base:                                   # one preset file per config section
  geometry: templates/configs/toy/geometry.yaml
  mesh: templates/configs/toy/mesh.yaml
  solver: templates/configs/toy/solver.yaml

overrides: {}                           # applied to every run

run_name: "L{geometry.length}"          # readable part of run folder names

groups:                                 # one group = one logical design variant
  - label: A_baseline
    tags: []
    overrides: {}
    sweep:
      mode: grid                        # grid = all combinations, zip = lockstep
      params:
        geometry.length: [2000, 3000, 4000]
```

Each run's config is: the presets → `overrides` → the group's `overrides` → the swept
values. Dotted keys address any value.

**Plan, then run.**

```bash
simflow run S001 --dry-run       # what would run, nothing executed
simflow run S001
```

Every run gets a number that is never reused, and a folder:

```
runs/A_baseline/r001_L2000/
├── config.yaml        # the full resolved config + a `run:` section
├── meta.json          # status, timings, stage keys, git commits, tool versions
├── summary.json       # every stage's scalar results, merged
├── geometry/          # one folder per stage: outputs, summary.json, STAGE.json
├── mesh/
└── solve/
```

**Add a group.** A group is a meaningful change, like a different gap:

```yaml
groups:
  - label: A_baseline
    sweep: {mode: grid, params: {geometry.length: [2000, 3000, 4000]}}
  - label: B_narrow-gap
    overrides: {geometry.gap: 2.0}
    sweep: {mode: grid, params: {geometry.length: [2000, 3000, 4000]}}
```

```bash
simflow run S001
```

```
CQ-S001_2026-12_resonator-length: 6 points, 3 to run
```

Only the three new points run. Change the solver instead (`overrides: {solver.eps_r: 11.7}`)
and six new runs are made, but they **link** to the existing `geometry/` and `mesh/`
folders (relative symlinks) instead of recomputing them; only `solve` runs.

The old runs become *orphans*: still there, marked `current = false` in the index.
`simflow clean S001` moves orphans that failed or never ran to `_trash/`; finished ones
stay unless you add `--include-done`.

> **Warning (known bug).** Don't use `clean --include-done` when newer runs link to the
> old runs' stages, as they do right after a solver-only change: the links break. If it
> happened, move the runs back from `_trash/`.

**Analyze.** In `analysis.ipynb`, or anywhere:

```python
import polars as pl
from simflow import Study

s = Study.open("S001")
df = s.runs(refresh=True)                   # one row per run
df.filter(pl.col("current")).select("group", "geometry.length", "res.f0_GHz", "res.Q0")
```

Columns are the run's metadata (`run`, `group`, `status`, `current`, `duration_s`, …),
its flattened config (`geometry.length`, …) and its results (`res.*`).

Write the conclusions in the README and set `status: done` in its front-matter.

### 4.2 Writing your own stages and pipeline

A **stage** is a function:

```python
def fn(cfg, inputs: dict[str, Path], out: Path) -> dict | None: ...
```

- `cfg` is the stage's config section (an OmegaConf `DictConfig`), plus `cfg._root`, the
  project root.
- `inputs` maps each upstream stage name to its folder.
- Write **only** into `out`. Return small scalars; they become the `res.*` columns. Big
  data goes into files.

Example: a cantilever resonance, two stages, in `pipelines/beam.py`:

```python
"""pipelines/beam.py: a cantilever's first resonance."""
import json, math
from pathlib import Path
from simflow import Pipeline, Stage


def geometry(cfg, inputs, out: Path) -> dict:
    g = {"L": cfg.length_um * 1e-6, "t": cfg.thickness_um * 1e-6}
    (out / "beam.json").write_text(json.dumps(g))
    return {"aspect": cfg.length_um / cfg.thickness_um}


def modal(cfg, inputs, out: Path) -> dict:
    g = json.loads((inputs["geometry"] / "beam.json").read_text())
    k = 1.875                                           # first mode of a cantilever
    f = k**2 / (2 * math.pi) * g["t"] / g["L"]**2 * math.sqrt(cfg.E / (12 * cfg.rho))
    (out / "modes.txt").write_text(f"{f}\n")
    return {"f1_kHz": round(f / 1e3, 3)}


BEAM = Pipeline(stages=[
    Stage("geometry", geometry, section="geometry"),
    Stage("modal", modal, section="material", upstream=["geometry"]),
])
```

Presets, one file per section:

```yaml
# templates/configs/beam/geometry.yaml
length_um: 200.0
thickness_um: 2.0
```

```yaml
# templates/configs/beam/silicon.yaml
E: 1.69e11       # Pa
rho: 2329.0      # kg/m3
```

A study type is just a folder you copy. The quickest path is a regular study, edited:

```bash
simflow new toy_sweep "cantilever length"     # CQ-S002
```

```yaml
# studies/CQ-S002_…/study.yaml
pipeline: pipelines.beam:BEAM
base:
  geometry: templates/configs/beam/geometry.yaml
  material: templates/configs/beam/silicon.yaml
run_name: "L{geometry.length_um}"
groups:
  - label: A_si
    sweep: {mode: grid, params: {geometry.length_um: [100, 200, 400]}}
```

```bash
simflow run S002
```

What the stage key covers. A stage reruns when its **key** changes. The key hashes:

- the stage's name and `version`
- its config section, **except keys starting with `_`** (execution details such as `_np`)
- the keys of its upstream stages
- its **fingerprint**, if it has one

Changing `material.E` reruns only `modal`; changing `geometry.length_um` reruns both.
Editing the *code* of `modal` does not change the key. Either bump the version,
`Stage("modal", modal, section="material", upstream=["geometry"], version=2)`, or give the
stage a fingerprint (see [Cookbook: fingerprint a stage](#fingerprint-a-stage-on-files-the-config-doesnt-see)).
On the next `simflow run`, finished runs whose stage version or fingerprint changed are
marked `stale` and rerun from the first changed stage.

What a stage prints, warns and logs goes to `<stage>/stage.log`. When a stage raises, the
run is marked `failed`, the traceback goes to `error.txt`, and the partial outputs stay in
`<run>/.<stage>.failed/`. Fix the code and run again: failed runs are retried.

To run an external program from a stage and keep its output:

```python
from simflow import run_cmd

def solve(cfg, inputs, out):
    run_cmd(["FreeFem++", "-nw", "model.edp"], cwd=out, log_name="freefem.log")  # raises on failure
    ...
```

and list the tool in the pipeline, so its version is recorded in every run:

```python
BEAM = Pipeline(stages=[...], tools={"FreeFem++": ["FreeFem++", "-v", "0", "-ns", "-nw"]})
```

### 4.3 A capacitance study with ZeroHeliumKit

The skeleton's `pipelines/zhk.py` defines two pipelines from ZeroHeliumKit stages:

```
ELECTROSTATIC: design -> mesh -> freefem_solve -> freefem_results    (capacitance matrix)
EIGENMODE:     design -> mesh -> palace_solve  -> palace_results     (Palace eigenmodes)
```

```bash
simflow new capacitance_sweep "trap radius" --tags trap     # CQ-S003
```

```yaml
pipeline: pipelines.zhk:ELECTROSTATIC

base:
  design: templates/configs/design/example_trap.yaml
  mesh: templates/configs/mesh/example_trap.yaml
  freefem: templates/configs/freefem/capacitance.yaml

run_name: "r{design.params.radius}_g{design.params.gap}"

groups:
  - label: A_sweep
    sweep:
      mode: grid
      params:
        design.params.radius: [1.5, 2.0, 2.5]
        design.params.gap: [1.0]
```

The design preset refers to a design **record** rather than a builder:

```yaml
# templates/configs/design/example_trap.yaml
ref: CQ-D001            # the example trap design, variant `default`
```

When the study is composed, simflow resolves `ref` into the design's `builder` and the
variant's `params`. Swept `design.params.radius` overrides a single value of them.

The mesh preset names layers and anchors of the design:

```yaml
extrude:
  wafer:  {layer: wafer, z_base: -5, height: 5,   physical_name: DIELECTRIC}
  metal:  {layer: top,   z_base: 0,  height: 0.1, physical_name: METAL}
  vacuum: {layer: wafer, z_base: 0,  height: 8,   physical_name: VACUUM, cut: [metal]}
pecs:
  trap: {layer: top, at: trap, volume: metal}
  gnd:  {layer: top, at: gnd,  volume: metal}
gmsh:
  dim: 3
  size_factor: 1.0
  fields:
    Box:
      - {Thickness: 4, VIn: 1.0, VOut: 4.0, box: [-5, 5, -5, 5, -2, 3]}
```

**Prototype one point first.** In `configure.ipynb` (from a plain script, put the calls
under `if __name__ == "__main__":`, because the FreeFEM stage starts worker processes):

```python
from simflow import Study, prototype

s = Study.open("S003")
[p.label for p in s.points()]                         # what the sweep expands to
rd = prototype(s, "r2", overrides={"design.params.radius": 2.0})
open(rd / "summary.json").read()                       # C_trap_trap, C_trap_gnd, ...
```

`prototype` runs into `studies/CQ-S003_…/_scratch/r2/` with the same pipeline. Run it again
with only a solver change and it reuses the design and mesh there.

**Run.**

```bash
simflow run S003
simflow status S003
```

Each run has `design/` (the GDS and a preview), `mesh/` (the gmsh mesh), `freefem_solve/`
and `freefem_results/`, each with a `stage.log`. Results are `res.C_<row>_<column>` in
units of ε₀·µm (1 = 8.854 aF).

> **Note.** ZeroHeliumKit 0.7.0 computes capacitances from surface flux, biased low by
> about 10–25%. Use them for trends until its variational method lands. The FreeFEM stage
> warns about this; the warning is in each run's `stage.log`.

**Is the mesh good enough?** The `mesh_convergence` study type sweeps refinement and
element order for one design:

```bash
simflow new mesh_convergence "trap mesh"      # sweeps mesh.gmsh.size_factor x freefem.ff_polynomial
simflow run S004
```

Its `analysis.ipynb` plots the change against the finest setting. Pick the cheapest
setting within your tolerance and put it into the presets.

**Edit the design code.** Change `components/electrodes.py`, which the example design
imports, and run again:

```bash
simflow run S003
```

```
CQ-S003_2026-12_trap-radius: 3 points, 3 to run (3 stale: fingerprinted code or a stage version changed)
```

The design stage's fingerprint covers the design's files and every project module they
import, so all three runs rerun from `design`. A change to a FreeFEM setting reruns only
the solve and results stages.

**On a cluster.**

```bash
simflow slurm S003          # writes jobs/<timestamp>_array.sh and _todo.txt
sbatch studies/CQ-S003_*/jobs/*_array.sh
```

The array script runs `simflow run-one <run folder>` per task. SLURM settings come from
`[slurm]` in `simflow.toml`. Per-run execution details go in `_` keys, which never change
a run's identity:

```yaml
overrides: {freefem._np: 32}
```

### 4.4 From notebook to design record

Designs start in a notebook. When one is worth keeping, it becomes a record.

```bash
simflow design new "charge qubit v3" --tags qubit     # CQ-D002
```

```
designs/CQ-D002_2026-12_charge-qubit-v3/
├── README.md          # status: draft | active | obsolete | abandoned; parent
├── design.py          # build(**params)
├── variants.yaml      # named parameter sets
└── design.ipynb       # iterate here
```

**`design.py`** has one function, `build(**params)`, returning a ZeroHeliumKit
`Structure`. Rules:

- **Pure**: no file writes, no globals; the same params give the same layout.
- **Logical layer names** (`top`, `wafer`, `via`); GDS numbers come from a process file.
- **Named anchors**: tapeouts place a design by an anchor; mesh configs pick electrodes by
  anchors.
- Pieces shared by several designs go in `components/` and are imported from there.

```python
from zeroheliumkit import Anchor, Layer, Square, Structure
from components.electrodes import ground_plane_with_trap


def build(radius: float = 2.0, gap: float = 1.0, size: float = 40.0) -> Structure:
    d = Structure()
    d.add(Layer("wafer", Square(size)))
    d.add(ground_plane_with_trap(size, radius, gap))
    d.anchors.add([Anchor((0, 0), 0, "trap"), Anchor((size / 2 - 1, 0), 0, "gnd")])
    return d
```

**`variants.yaml`** names parameter sets. `base:` inherits another variant; its own keys
win:

```yaml
default:  {radius: 2.0, gap: 1.0, size: 40.0}
wide_gap: {base: default, gap: 2.0}
big:      {base: wide_gap, radius: 3.0}      # radius 3.0, gap 2.0, size 40.0
```

In the notebook:

```python
from simflow import Design

d = Design.open("D002")
d.variants()                  # {'default': {...}, 'wide_gap': {...}, 'big': {...}}
lay = d.layout("wide_gap")    # rebuilt from the current files (a ZHK Layout)
lay.cells[""].quickplot()     # the design's Structure
```

**Build** writes a GDS and a preview per variant:

```bash
simflow design build D002                # every variant
simflow design build D002 wide_gap       # just one
```

```
designs/CQ-D002_…/build/
├── default.gds  default.png
├── wide_gap.gds wide_gap.png
└── build.yaml     # params, sha256, top cell, process, versions, rule violations
```

GDS layer numbers come from the process (`[designs] default_process` in `simflow.toml`,
or `--process`). The top cell is `CQ_D002_wide_gap`. Rule violations (minimum feature
and spacing) are recorded in `build.yaml` but don't stop the build; tapeouts enforce them.

**Fork** for a structural change. The fork gets a new ID and `parent: CQ-D002`; its code
and variants are copied, the notebook starts fresh:

```bash
simflow design fork D002 "charge qubit v4"     # CQ-D003
```

Variant tweaks stay in the same design; changes that make old results incomparable
deserve a fork.

### 4.5 A tapeout, from dies to fab package

A tapeout is several dies, each a frame with design variants placed on it.

**1. A process for your fab.** Copy `assets/processes/example.yaml`:

```yaml
# assets/processes/fabx_nb2026.yaml
name: fabx_nb2026
fab: FabX
layers:                         # logical name -> [GDS layer, datatype]
  wafer: [0, 0]
  top:   [1, 0]
  via:   [3, 0]
  frame: [10, 0]
  label: [63, 0]
rules:                          # light checks, µm
  min_feature: {top: 0.5}
  min_spacing: {top: 0.5}
deliverables:
  cell_names: {charset: "A-Za-z0-9_", max_len: 32}
  gds_name: "{tapeout}_{die}.gds"
```

```bash
simflow processes              # lists and validates every process file
```

**2. The tapeout.**

```bash
simflow tapeout new "fab run 12" --process fabx_nb2026      # CQ-T001
```

```
tapeouts/CQ-T001_2026-12_fab-run-12/
├── README.md       # status: draft -> released -> fabricated -> measured; process; fab
├── tapeout.yaml    # the dies
├── dies.py         # frame builders
└── tapeout.ipynb
```

**3. The dies.** In `tapeout.yaml`:

```yaml
process: fabx_nb2026
margin: 5                       # keep-out around each placed design (µm)
footprint: bbox                 # bbox | hull | exact

dies:
  A:
    frame: {builder: "dies.py:frame_std",
            params: {size: [3000, 3000], lane: 100, marker_size: 100, label: "{ref}", label_height: 50}}
    place:
      q1: {design: CQ-D002, variant: default,  anchor: trap, at: [1000, 1500]}
      q2: {design: CQ-D002, variant: wide_gap, anchor: trap, at: [2000, 1500], rot: 90}
  B:
    frame: {builder: "dies.py:frame_std", params: {size: [3000, 3000], label: "{ref}"}}
    place:
      qubit_v4_mirrored_corner: {design: CQ-D003, variant: default, anchor: trap, at: [50, 1500], mirror: true}
```

A placement puts the design's `anchor` at `at` (die coordinates, lower-left = 0, 0) after
mirroring and rotating `rot` degrees counter-clockwise. `{ref}` in a frame's string
params becomes `CQ-T001-A`. A frame builder returns a Structure with a `_usable` layer:
the area placements must stay inside.

**4. Check.** Builds everything in memory, writes nothing, and reports every problem at
once:

```bash
simflow tapeout check T001
```

```
CQ-T001: 2 problem(s)
  - CQ-T001-B: qubit_v4_mirrored_corner is not inside the die's usable area (900 um² outside)
  - CQ-T001-B: cell name 'CQ_T001_B_qubit_v4_mirrored_corner' is 34 characters (max 32)
```

Mistakes in `tapeout.yaml` itself (an unknown design or variant, a missing key) are
reported first, all together, by their place in the file:

```
CQ-T001: 1 problem(s)
  - dies.A.place.q2.variant: CQ-D002 has no variant 'wide-gap'; variants: default, wide_gap
```

**5. Build** and look at the previews (placement names are labeled):

```bash
simflow tapeout build T001
open tapeouts/CQ-T001_*/build/A.png
```

**6. Release.** Commit first: a release needs a clean git tree, with every file it uses
tracked.

```bash
git add -A && git commit -m "CQ-T001 ready"
simflow tapeout release T001 --note "submitted to FabX, run 12"
git add -A && git commit -m "release CQ-T001"
```

```
tapeouts/CQ-T001_…/
├── fab/                         # send this to the fab (not in git; read-only)
│   ├── CQ-T001_A.gds  CQ-T001_B.gds
│   ├── CQ-T001_dies.csv  CQ-T001_layers.csv
│   └── A.png  B.png
└── release/                     # commit this
    ├── manifest.yaml            # sha256 of every file, dies, placements + params, commits
    ├── env.lock                 # conda list --explicit
    └── source/                  # the designs, components, process and frames used
```

The README now says `status: released`. A released tapeout never changes: to change it,
fork it (`simflow tapeout fork T001 "fab run 13"`).

**7. Verify, any time later.**

```bash
simflow verify T001              # every checksum
simflow verify T001 --rebuild    # rebuild every die from release/source alone, compare
simflow design used-in D002      # where a design was fabricated
```

```
CQ-T001: OK (rebuilt from release/source)
```

`--rebuild` accepts identical bytes, or identical geometry (zero XOR area on every layer)
when a newer ZeroHeliumKit writes different bytes.

**Git keeps the proof; `data_root` keeps the bytes.** The fab package lives outside git;
set `data_root` to backed-up storage before releasing (see the cookbook).

### 4.6 Simulating what was fabricated

A study can simulate a design as it is now, or exactly what a released tapeout used:

```yaml
# a preset or study.yaml
design: {ref: "D002:wide_gap"}               # current code, the variant's params
design: {ref: D002, params: {gap: 1.5}}      # params override single values
design: {ref: T001-A/q2}                     # die A, placement q2 of released CQ-T001
```

A released placement resolves to the **frozen** source in `release/source/` and the
params in the manifest. Later edits to the design or its components never rerun it, while
runs referring to `D002` rerun on every edit.

Compare live and fabricated in one study by sweeping the reference:

```yaml
groups:
  - label: A_live-vs-fab
    sweep:
      mode: grid
      params:
        design.ref: ["D002:wide_gap", T001-A/q2]
```

Each run's `config.yaml` shows the resolved `builder`, `params` and the reference as
written (`_ref`). A released reference with `variant` or `params` is an error: it would no
longer be what was fabricated.

---

## 5. Cookbook

### Sweeps

**Grid vs zip.**

```yaml
sweep:
  mode: grid                  # 3 x 2 = 6 runs
  params:
    design.params.radius: [1.5, 2.0, 2.5]
    freefem.ff_polynomial: [1, 2]
```

```yaml
sweep:
  mode: zip                   # 3 runs: (1.5, 0.5), (2.0, 1.0), (2.5, 1.5)
  params:
    design.params.radius: [1.5, 2.0, 2.5]
    design.params.gap: [0.5, 1.0, 1.5]
```

**Sweep an entry of a list.** Use its index:

```yaml
params:
  mesh.gmsh.fields.Box.0.VIn: [2.0, 1.0, 0.5]
run_name: "vin{mesh.gmsh.fields.Box.0.VIn}"
```

**Swap a whole preset in one group.**

```yaml
groups:
  - label: A_p1
    sweep: {...}
  - label: B_fine-mesh
    base: {mesh: templates/configs/mesh/fine.yaml}
    sweep: {...}
```

**Override a nested dict.** A dict value merges into the existing one; it doesn't replace
it:

```yaml
overrides:
  freefem.dielectric_constants: {DIELECTRIC: 11.45}     # VACUUM and METAL kept
```

**Sweep over designs.**

```yaml
params:
  design.ref: [D002, "D002:wide_gap", D003]
```

### Running

**Rerun a stage on purpose.**

```bash
simflow run S003 --force freefem_solve         # that stage and everything downstream
simflow run S003 --force all
simflow run S003 --group B_fine-mesh           # one group only
simflow run S003 --no-retry-failed             # leave failed runs alone
```

**Rerun one run folder** (what SLURM tasks do):

```bash
simflow run-one studies/CQ-S003_…/runs/A_sweep/r002_r2_g1
```

**Read a failure.**

```bash
simflow status S003                     # failed runs and their failed stage
cat studies/CQ-S003_…/runs/A_sweep/r002_*/error.txt
ls studies/CQ-S003_…/runs/A_sweep/r002_*/.mesh.failed/     # partial outputs + stage.log
```

**Clean up after editing physics values.** Edited values create new runs; the old ones
become orphans:

```bash
simflow clean S003 --dry-run
simflow clean S003                  # failed/planned orphans -> _trash/
simflow clean S003 --include-done   # finished orphans too (see the warning in 4.1)
```

simflow never deletes; empty `_trash/` yourself when sure.

**MPI ranks, launcher, timeouts** are `_` keys, never hashed:

```yaml
overrides: {palace._np: 32, palace._launcher: srun, freefem._timeout: 7200}
```

### Fingerprint a stage on files the config doesn't see

A stage that reads code or data files should hash them, so editing them reruns it:

```python
import hashlib
from pathlib import Path
from simflow import Stage

def table_fingerprint(cfg) -> str:
    p = Path(cfg._root) / cfg.table          # _root: the project root
    return hashlib.sha256(p.read_bytes()).hexdigest()

LOOKUP = Stage("lookup", lookup, section="lookup", fingerprint=table_fingerprint)
# or fingerprint="pipelines.common:table_fingerprint"
```

ZeroHeliumKit's design stage already fingerprints the builder's files and the project
modules they import. For data files a design reads, list them in the design section:

```yaml
design:
  ref: D002
  fingerprint_files: [root:components/data/table.csv]     # or a path relative to the design folder
```

### Results across studies and projects

```python
import polars as pl
from simflow import all_runs, all_records, find_root

runs = all_runs(find_root())                        # every run of this project
(runs.filter(pl.col("status") == "done")
     .group_by("study").agg(pl.col("res.C_trap_trap").mean()))

all_records("design")                               # designs of every registered project
all_records("study").filter(pl.col("status") == "done")
```

### Projects and records

**Choose ID prefixes.** In `simflow.toml`:

```toml
id_prefix = "CQ-S"
[ids]
design = "CQ-DES"
tapeout = "CQ-FAB"
```

Set them before the first record: records are found by their ID pattern, so records made
under an old prefix are no longer found.

**Big data on another disk.**

```toml
data_root = "/Volumes/data/ChargeQubit"      # or relative to the project root
```

Run folders, design and tapeout builds and fab packages go there, symlinked into the
records. Put it on backed-up storage: released GDS files live there.

**Several projects.**

```bash
simflow projects                  # registered projects
simflow register ~/Projects/Other/sim
simflow list --all                # studies of every project
simflow list --kind design --all
```

**Your own study type.** Copy a study folder's `README.md`, `study.yaml` and notebooks to
`templates/study_types/<name>/` (this project) or `~/.config/simflow/study_types/<name>/`
(all your projects). Placeholders `{{id}} {{title}} {{type}} {{created}} {{tags}}
{{slug}} {{project}}` are filled in by `simflow new`. `simflow types` shows where each
type comes from; the project wins over yours, yours over built-in.

**Your own design or tapeout template.** Same idea:
`templates/record_types/design/` or `templates/record_types/tapeout/` (or under
`~/.config/simflow/record_types/`).

### Designs and tapeouts

**A frame shared by tapeouts.** Put it in `components/frames.py` and refer to it as a
module:

```yaml
frame: {builder: "components.frames:frame_std", params: {size: [5000, 5000]}}
```

**Check only some dies, or another process.**

```bash
simflow tapeout check T001 A
simflow tapeout build T001 B --process fabx_nb2027 --no-preview
```

**Change a released tapeout.**

```bash
simflow tapeout fork T001 "fab run 13"         # CQ-T002, draft, parent CQ-T001
```

**After the chips arrive.** Set `status: fabricated`, later `measured`, in the tapeout's
README. Refer to a chip position as `CQ-T001-A/q2` in notes and studies.

**Verify after upgrading ZeroHeliumKit.**

```bash
simflow verify T001 --rebuild
```

Identical geometry with different bytes passes, with a note of the changed versions.

### In a notebook

```python
from simflow import Study, Design, Tapeout, prototype, run_study, parse_ref, find_root

s = Study.open("S003")
s.meta                                  # README front-matter
pts = s.points()                        # Point(group, tags, swept, cfg, label, config_hash)
cfg = s.compose_group("A_sweep", {"design.params.radius": 3.0})
rd = prototype(s, "big", overrides={"design.params.radius": 3.0})
df = run_study(s, group="A_sweep")      # same as `simflow run`
s.summary("r002")                       # a run's summary.json

t = Tapeout.open("T001")
t.check()                               # [] or every problem
parse_ref(find_root(), "T001-A/q2")     # Ref(kind='tapeout', id='CQ-T001', die='A', placement='q2')
```

Edited project modules are reloaded on the next `prototype`, `run_study`,
`Design.layout`, design build or tapeout check, so a long-lived kernel never runs stale
code.

---

## 6. Reference

### 6.1 Project layout

```
<Project>/sim/
├── simflow.toml           settings (below)
├── environment.yml        the env this project expects
├── README.md  CONVENTIONS.md  .gitignore
├── pipelines/             zhk.py (ELECTROSTATIC, EIGENMODE), toy.py (TOY)
├── components/            layout pieces shared by designs (fingerprinted)
├── templates/
│   ├── configs/           presets per section: design/ mesh/ freefem/ palace/ toy/
│   ├── study_types/       project study types
│   └── record_types/      project design/tapeout templates (optional)
├── assets/processes/      <name>.yaml per fab process
├── studies/   INDEX.md + <ID>_<YYYY-MM>_<slug>/
├── designs/   INDEX.md + <ID>_<YYYY-MM>_<slug>/
├── tapeouts/  INDEX.md + <ID>_<YYYY-MM>_<slug>/
└── notebooks/  sandbox/  tests/
```

Not in git: `studies/*/runs`, `_scratch`, `_trash`, `designs/*/build`,
`tapeouts/*/build`, `tapeouts/*/fab`, Parquet files. In git: everything else, including
`INDEX.md` and `tapeouts/*/release/`.

### 6.2 `simflow.toml`

| key | default | meaning |
|---|---|---|
| `name` | folder name | project name |
| `id_prefix` | `S` | study ID prefix (`CQ-S` → `CQ-S001`) |
| `[ids] study / design / tapeout` | prefix with final `S` → `D` / `T` | per-kind prefixes |
| `id_digits` | `3` | digits in IDs |
| `requires` | | engine version specifier; warns on mismatch |
| `code_paths` | `["."]` | folders put on `sys.path` |
| `studies_dir` / `designs_dir` / `tapeouts_dir` | `studies` / `designs` / `tapeouts` | record folders |
| `templates_dir` | `templates` | presets, study types, record templates |
| `data_root` | | big data of every kind, symlinked into records |
| `runs_root` | | older, studies only |
| `[slurm]` | | `time`, `ntasks`, `cpus_per_task`, `max_parallel`, `setup`, `extra` |
| `[designs] backend` | | layout backend, e.g. `zeroheliumkit.sim:layout_backend` |
| `[designs] default_process` | | process for design builds and new tapeouts |

### 6.3 `study.yaml`

| key | meaning |
|---|---|
| `pipeline` | `module:attribute` of a `Pipeline` |
| `base` | section → preset path |
| `overrides` | dotted key → value, every run |
| `run_name` | label template, e.g. `"r{design.params.radius}"` |
| `groups[]` | `label`, `tags`, `overrides`, `base`, `run_name`, `sweep: {mode: grid\|zip, params}` |

Order: study `base` → group `base` → study `overrides` → group `overrides` → swept
values → `ref` resolved.

Study README front-matter: `id`, `title`, `type`, `status` (planned | running | done |
archived | abandoned), `created`, `tags`, `related`.

### 6.4 Config sections and `ref`

- Keys starting with `_` are execution details: stored, never hashed. Exception:
  `_source`, set by released references.
- `_root` is added at call time (project root, or the frozen source of a released
  reference) and never stored.
- A section with `ref`:

| form | resolves to |
|---|---|
| `ref: CQ-D007` | `designs/<folder>/design.py:build`, variant `default`'s params |
| `ref: "CQ-D007:wide_gap"` or `ref: CQ-D007` + `variant: wide_gap` | that variant |
| `+ params: {...}` | merged over the variant's params |
| `ref: CQ-T003-A/q1` | the frozen builder in `release/source/`, the manifest's params, `_source` |

### 6.5 Designs

- `design.py`: `build(**params) -> layout`, pure, logical layer names, named anchors.
- `variants.yaml`: `name: {param: value, base: other}`.
- README front-matter: `id`, `title`, `status` (draft | active | obsolete | abandoned),
  `parent`, `created`, `tags`.
- `build/build.yaml`: `design`, `process {name, sha256}`, `versions`,
  `variants.<v> {params, gds, top_cell, sha256, built, preview, violations}`.

### 6.6 Processes

`assets/processes/<name>.yaml`:

| key | meaning |
|---|---|
| `name`, `fab`, `notes` | |
| `layers` | logical name → `[layer, datatype]` |
| `rules.min_feature`, `rules.min_spacing` | layer → µm |
| `deliverables.cell_names` | `{charset, max_len}` |
| `deliverables.gds_name` | default `"{tapeout}_{die}.gds"` |
| `deliverables.top_cell` | default `"{tapeout}_{die}"` |
| `deliverables.die_list` | `{name, columns}`, columns from `die, file, top_cell, width_um, height_um, sha256` |
| `deliverables.layer_map` | `{name, columns}`, columns from `name, layer, datatype` |

Templates may use `{tapeout}`, `{die}`, `{project}`.

### 6.7 Tapeouts

`tapeout.yaml`:

| key | meaning |
|---|---|
| `process` | process name |
| `margin` | keep-out around each footprint, µm |
| `footprint` | `bbox` \| `hull` \| `exact` |
| `dies.<die>.frame` | `{builder: "dies.py:fn" \| "module:fn", params}`; string params may use `{tapeout}`, `{die}`, `{ref}` |
| `dies.<die>.place.<name>` | `{design, variant, anchor, at: [x, y], rot, mirror}` |

README front-matter: `status` (draft | released | fabricated | measured | abandoned),
`process`, `fab`, `parent`, `submitted`, and after release `released`, `release_note`.

References: `CQ-T003` (tapeout), `CQ-T003-A` (die), `CQ-T003-A/q1` (placement).

### 6.8 Run folder

```
runs/<group>/r<NNN>_<label>/
├── config.yaml     full config + run: {id, name, study, group, tags, swept}
├── meta.json       format, status, config_hash, planned/started/finished, duration_s,
│                   stages{name: {key, status, duration_s, linked_from}}, env{...},
│                   failed_stage, failed_dir, error
├── summary.json    merged stage results
├── error.txt       traceback, if failed
├── <stage>/        STAGE.json (completion marker), summary.json, stage.log, outputs
└── .<stage>.failed/  the latest failure of that stage
```

Run status: `planned` → `running` → `done` | `failed`. At planning time: `new`, `stale`.

### 6.9 CLI

| command | does |
|---|---|
| `simflow init [DIR] --prefix CQ-S [--name N] [--no-register]` | new project |
| `simflow register [DIR]` / `simflow projects` | project registry |
| `simflow types` | study types and where they come from |
| `simflow new TYPE "title" [--tags a,b]` | new study |
| `simflow list [--kind study\|design\|tapeout] [--all]` | records |
| `simflow plan STUDY` | create folders for new points |
| `simflow run STUDY [--group G] [--force STAGE… \| all] [--dry-run] [--no-retry-failed]` | run |
| `simflow run-one RUN_DIR [--force STAGE…]` | one run (SLURM tasks) |
| `simflow status STUDY` | counts and failures |
| `simflow index [STUDY]` | rebuild Parquet and `INDEX.md` |
| `simflow slurm STUDY` | array job script |
| `simflow clean STUDY [--include-done] [--dry-run]` | orphans → `_trash/` |
| `simflow design new "title" [--tags]` | new design |
| `simflow design fork ID "title" [--tags]` | copy with `parent` |
| `simflow design build ID [VARIANT…] [--process P] [--no-preview]` | GDS + previews |
| `simflow design used-in ID` | released placements |
| `simflow processes` | list and validate processes |
| `simflow tapeout new "title" [--process P] [--tags]` | new tapeout |
| `simflow tapeout check ID [DIE…] [--process P]` | every problem |
| `simflow tapeout build ID [DIE…] [--process P] [--no-preview]` | die GDS + previews |
| `simflow tapeout release ID --note "…"` | fab package + release |
| `simflow tapeout fork ID "title" [--tags]` | new draft |
| `simflow verify ID [--rebuild]` | checksums, rebuild |

Records accept the full ID, a short ID without the project part (`S012`, `D007`) or a
number.

### 6.10 Python API

Everything below is importable from `simflow` unless a module is named.

**Pipelines**

- `Stage(name, fn, section, upstream=[], version=1, fingerprint=None)`: `fn(cfg, inputs,
  out) -> dict | None`; `fingerprint(cfg) -> str` or `"module:function"`.
- `Pipeline(stages, tools={})`: `tools` maps a name to a version command.
  `.sections` lists config sections in order.
- `run_cmd(cmd, cwd, log_name="solver.log", env=None)`: run a program, log its output to
  `cwd/log_name`, raise on a non-zero exit.

**Records** (all have `.path`, `.root`, `.id`, `.name`, `.meta` and `Cls.open(ref=".",
root=None)`, which accepts a path, a full or short ID, or a number)

- `Study`
  - `.definition` (study.yaml), `.pipeline`, `.runs_dir`, `.run_dirs()`, `.run("r007")`
  - `.points() -> list[Point]`, `.compose_group(group=None, overrides=None)`
  - `.runs(refresh=False) -> polars.DataFrame`, `.summary("r007") -> dict`
- `Design`
  - `.builder`, `.variants() -> dict`, `.params(variant="default")`
  - `.layout(variant="default")`: the built layout, current files
  - `.build(variants=None, process=None, preview=True) -> dict` (build.yaml)
- `Tapeout`
  - `.spec() -> (options, dies)`, `.process(name=None)`
  - `.check(dies=None, process=None) -> list[str]`
  - `.layouts(dies=None, process=None) -> (process, {die: BuiltDie})`, raises
    `simflow.tapeout.TapeoutError`
  - `.build(dies=None, process=None, preview=True) -> dict`
- `parse_ref(root, "CQ-T003-A/q1") -> Ref(kind, id, die, placement, variant)`
- `find_root(start=None) -> Path`

**Running**

- `plan(study, dry_run=False, group=None) -> list[dict]`
- `run_study(study, group=None, force=(), dry_run=False, retry_failed=True) -> DataFrame`
- `run_one(run_dir, pipeline=None, force=()) -> status`
- `prototype(study, name="proto", group=None, overrides=None, force=()) -> Path`
- `orphans(study) -> list[Path]`, `clean(study, include_done=False, dry_run=False)`

**Indexes**

- `build_study_index(study)`, `build_index(root, kind="study")`, `build_studies_index(root)`
- `all_runs(root)`: runs of every study of a project
- `all_records(kind="study")`, `all_studies()`: every registered project

**Creating records** (functions, not in the top-level namespace)

- `simflow.scaffold.init_project(target, name, id_prefix="S", register=True)`
- `simflow.scaffold.new_study(root, study_type, title, tags=None) -> Path`
- `simflow.design.new_design(root, title, tags=None)`, `fork_design(root, ref, title)`
- `simflow.tapeout.new_tapeout(root, title, tags=None, process="")`, `fork_tapeout(root, ref, title)`

**Release** (`simflow.release`)

- `preflight(t) -> list[str]`: reasons a release would be refused
- `release(t, note="") -> dict`: the manifest; raises `ReleaseError`
- `verify(t, rebuild=False) -> {"ok", "problems", "notes"}`
- `used_by(root, design_id) -> [{tapeout, die, placement, ref, variant, params}]`

**Layout** (`simflow.layout`)

- `load_backend(root)`, `load_process(root, name=None) -> Process`
  (`.layers`, `.rules`, `.cell_names`, `.deliverable(key)`, `.sha256`)

### 6.11 Writing a layout backend

simflow does no geometry itself; it calls an object named in `[designs] backend`. Layouts
are opaque to simflow: it only passes them back.

| function | needed for |
|---|---|
| `build(builder, params, root=) -> layout` | designs |
| `write_gds(layout, path, layer_map, top_cell, cell_names=None)` | designs |
| `preview(layout, path, labels=None)` | designs |
| `check(layout, layers, rules) -> list` | optional: rule violations |
| `versions() -> dict` | optional: recorded in builds and manifests |
| `anchors`, `place`, `footprint`, `compose`, `usable_area` | tapeouts |
| `cell_names`, `placement_problems` | optional, tapeouts |
| `diff(gds_a, gds_b, layers) -> {layer: xor_area}` | optional: `verify --rebuild` |

ZeroHeliumKit's is `zeroheliumkit.sim:layout_backend`; the test suite's stub backends
(`tests/test_designs.py`, `tests/test_tapeouts.py`) show the minimum.

---

## 7. Troubleshooting

| symptom | cause and fix |
|---|---|
| `no simflow.toml found` | run inside a project, or pass a path |
| `… has none of this project's ID prefixes` | the ID matches no kind's prefix; check `[ids]` or use the full ID |
| a run didn't rerun after a code edit | the stage has no fingerprint: bump `Stage.version` or add one |
| every run reruns after an unrelated edit | the fingerprint covers that file (it's imported by the design); expected |
| `module X has no attribute` in a notebook after editing | call `prototype` / `run_study` again; they reload project modules |
| `can't be released: … git tree is not clean` / `is not tracked by git` | commit and retry; release lists every reason at once |
| `ModuleNotFoundError: No module named '__main__'` in `freefem_solve` | `prototype`/`run_study` called from `python -` or `-c`; use a notebook or a script file with an `if __name__ == "__main__":` guard |
| `fab/… is missing (is data_root mounted?)` | `data_root` disk not mounted |
| `verify --rebuild` reports XOR areas | the geometry changed: a ZHK upgrade changed a shape; the release keeps the original |
| `simflow.toml requires …, installed …` | engine version outside `requires`; upgrade or pin |
| capacitances look 10–25% low | ZHK 0.7.0 flux method; see 4.3 |
| broken `geometry`/`mesh` links after `simflow clean --include-done` | known bug: a trashed run owned stages newer runs link to; move it back from `_trash/` |
