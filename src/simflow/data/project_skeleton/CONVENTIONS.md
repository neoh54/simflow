# Conventions

Edit this to match your team. Everything here is something a config file *assumes* but
doesn't say.

## Units
- Lengths in configs and designs: **µm**. Palace: `Model.L0: 1.0e-6` so mesh units = µm.
- Frequencies: **GHz**. Voltages: **V**. Temperatures: **K**.
- Capacitances from FreeFEM (`C_<a>_<b>`): **ε0·µm** (1 = 8.854 aF). The diagonal is
  negative. **Known issue in ZHK 0.7.0:** they come from the electric flux at the
  electrode surfaces, biased low by ~10–25% and asymmetric (`C_a_b` ≠ `C_b_a` by ~5–10%),
  and the error doesn't shrink with refinement. Use them for trends until ZHK's variational
  method lands; never symmetrize silently.
- Result keys you add yourself carry their unit as a suffix: `f0_GHz`, `E_Vpm`, `C_fF`.

## Coordinates, layers and groups
- Origin: chip center. z = 0 at the substrate top surface; helium film at z > 0.
- Designs use **layer names** (`wafer`, `top`, …), never GDS numbers; numbers come from a
  layer map only when a GDS is written for a fab.
- Electrodes are picked by **anchor** names in the design (`pecs: {trap: {at: trap}}`).
- Mesh physical groups ↔ meaning ↔ Palace attributes (Palace configs may use the names):

| layer | physical group (volume) | meaning |
|---|---|---|
| `wafer` (below z=0) | `DIELECTRIC` | substrate |
| `top` | `METAL` | metal film; electrodes are named surfaces (`trap`, `gnd`) |
| `wafer` (above z=0) | `VACUUM` | vacuum / helium region |

## Naming
- Study folder: `S###_YYYY-MM_short-slug` (ID never reused).
- Group label: `A_short-name`, `B_...`; the letter keeps folders ordered.
- Run folder: `r###_<label>`; `r###` is unique within a study → refer to runs as `S012/r007`.
- Config keys starting with `_` (`_np`, `_launcher`, `_executable`, `_timeout`) are
  execution details: recorded, but they never change a run's identity. Leave `_np` unset
  in presets (the available cores are used); set it per study or group for clusters,
  e.g. `overrides: {palace._np: 32, palace._launcher: srun}`.

## Study status (README front-matter)
`planned` → `running` → `done` → `archived` (raw fields pruned) · or `abandoned`

## Files: who writes what
| file | written by | edit by hand? |
|---|---|---|
| `README.md`, `study.yaml`, notebooks | you | yes |
| `runs/**/config.yaml`, `meta.json`, `summary.json` | simflow | never |
| `runs.parquet`, `studies/index.parquet`, `INDEX.md` | `simflow index` | never (regenerable) |
| `derived/` | analysis notebooks/scripts | regenerable |
| `environment.txt` | `simflow run` (appends) | no |

## Rules
- This project is **never pip-installed**. simflow puts `code_paths` on `sys.path`; an
  installed copy could be imported instead of the files the fingerprint hashes.
- Studies are append-only once `done`: add a group or start a new study instead of
  overwriting runs.
- Design code is fingerprinted automatically (the builder's folder plus the project
  modules it imports). Data files that code reads are not: list them in the design
  config's `fingerprint_files` (relative to the builder's folder).
- Bump `Stage(version=...)` when a stage's code in `pipelines/` changes its results;
  finished runs are then rerun from that stage on.
- Designs use logical layer names (`top`, `wafer`, ...) only; GDS layer numbers come from
  a process file in `assets/processes/` when a GDS is written. A layer missing from the
  process is an error.
- `design.py` is pure: no file writes, no globals; the same params give the same layout.
  Fork a design (`simflow design fork`) for a structural change you'll want to compare.
- Tapeouts: die coordinates in µm with the lower-left corner at (0, 0). A placement puts
  a design's named anchor at `at`, after mirroring and rotating about that anchor, so a
  design that grows keeps its port where it was placed. Place by meaningful anchors
  (`port1`, `center`), never by raw polygon coordinates.
- References: a die is `<tapeout ID>-<die>` (`CQ-T003-A`), a placement
  `<tapeout ID>-<die>/<name>` (`CQ-T003-A/q1`), a variant `<design ID>:<variant>`. Never
  rename dies or placements once a tapeout is released.
- Releasing: commit everything first (the release refuses a dirty tree or untracked
  files), then `simflow tapeout release`, then commit the tapeout's `release/` folder and
  README. A released tapeout never changes; `fab/` (the GDS sent to the fab) is read-only
  and not in git, so keep `data_root` on backed-up storage. `simflow verify <ID>` checks
  the files; `--rebuild` rebuilds them from `release/source/`.
- Studies refer to designs by ID: `design: {ref: D007:wide_gap}` (the current code and
  the variant's params; `params` override single values), or to a released placement:
  `design: {ref: T003-A/q1}` (the release's frozen code and params, which never change).
  `ref` can be swept. The resolved run config shows `builder`, `params` and `_ref`.
- Don't set `layer_map` in simulation design configs: it changes the design stage's key
  and reruns meshes and solves for nothing.
- A failed stage keeps its partial outputs and logs in `<run>/.<stage>.failed/`.
- Conclusions go in the study README, not only in notebooks.
- Data retention for `archived` studies: keep `config.yaml`, `meta.json`, `summary.json`,
  `derived/`, `figures/`; full field outputs (`palace_solve/postpro/paraview`, `freefem_solve/results`) may be deleted.
