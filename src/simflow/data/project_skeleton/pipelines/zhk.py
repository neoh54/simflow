"""Pipelines of project {{project}} built from ZeroHeliumKit's stage functions.

    design -> mesh -> freefem_solve -> freefem_results     (ELECTROSTATIC: capacitances)
    design -> mesh -> palace_solve  -> palace_results      (EIGENMODE: Palace)

Refer to them from study.yaml as `pipeline: pipelines.zhk:ELECTROSTATIC`. Config sections
(one preset each, see templates/configs/): design, mesh, freefem | palace.

- The design stage's fingerprint hashes the builder's files and the project modules they
  import (e.g. components/), so editing design code reruns design, mesh and solve.
- Solve and results are separate stages: a change in how results are read (a new ZHK
  parser) bumps only the results stage.
- Keys starting with "_" are execution details, never hashed: _np, _launcher (srun on a
  cluster), _executable, _timeout. Leave _np unset to use the cores available.
"""
from simflow import Pipeline, Stage
from zeroheliumkit import sim

# Version commands recorded in each run's meta.json (a tool that isn't found is noted).
TOOLS = {
    "gmsh": ["gmsh", "--version"],
    "FreeFem++": ["FreeFem++", "-v", "0", "-ns", "-nw"],
    "palace": ["palace", "--version"],
}

DESIGN = Stage("design", sim.design, section="design",
               fingerprint="zeroheliumkit.sim:design_fingerprint")
MESH = Stage("mesh", sim.gmsh_mesh, section="mesh", upstream=["design"])

ELECTROSTATIC = Pipeline(
    stages=[
        DESIGN,
        MESH,
        Stage("freefem_solve", sim.freefem_solve, section="freefem", upstream=["mesh"]),
        Stage("freefem_results", sim.freefem_results, section="freefem",
              upstream=["freefem_solve"]),
    ],
    tools=TOOLS,
)

EIGENMODE = Pipeline(
    stages=[
        DESIGN,
        MESH,
        Stage("palace_solve", sim.palace_solve, section="palace", upstream=["mesh"]),
        Stage("palace_results", sim.palace_results, section="palace",
              upstream=["palace_solve"]),
    ],
    tools=TOOLS,
)
