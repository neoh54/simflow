# Conventions

Edit this to match your team. Everything here is something a config file *assumes* but
doesn't say.

## Units
- Lengths in configs: **µm**. Palace: set `Model.L0: 1.0e-6` so mesh units = µm.
- Frequencies: **GHz**. Voltages: **V**. Temperatures: **K**.
- Result keys carry their unit as a suffix: `f0_GHz`, `E_Vpm`, `C_fF`.

## Coordinates and geometry
- Origin: chip center. z = 0 at the substrate top surface; helium film at z > 0.
- GDS layers ↔ meaning ↔ gmsh physical groups ↔ Palace attributes:

| GDS layer | meaning | physical group | Palace attribute |
|---|---|---|---|
| 1 | metal (ground, center pin) | `metal` | 3 (PEC) |
| 2 | helium channel | `helium` | 1 |
| — | substrate volume | `substrate` | 2 |

## Naming
- Study folder: `S###_YYYY-MM_short-slug` (ID never reused).
- Group label: `A_short-name`, `B_...`; the letter keeps folders ordered.
- Run folder: `r###_<label>`; `r###` is unique within a study → refer to runs as `S012/r007`.
- Config keys starting with `_` (`_np`, `_executable`) are execution details:
  recorded, but they never change a run's identity.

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
- Studies are append-only once `done`: add a group or start a new study instead of
  overwriting runs.
- Bump `Stage(version=...)` when a stage's code changes its results.
- Conclusions go in the study README, not only in notebooks.
- Data retention for `archived` studies: keep `config.yaml`, `meta.json`, `summary.json`,
  `derived/`, `figures/`; full field outputs (`solve/postpro/paraview`) may be deleted.
