"""Pipelines of project {{project}}: which stages, in which order, with which configs.

Stage functions come from the shared library when they're reusable, and from this
folder when they're specific to this project:

    from zeroheliumkit.sim import gds_geometry, gmsh_mesh, palace_solve   # shared (once it exists)
    from .common import make_geometry                                     # project-specific
"""
from simflow import Pipeline, Stage

from .common import make_geometry, make_mesh, solve

# Version commands recorded in each run's meta.json (only if the tool is on PATH).
TOOLS = {
    "gmsh": ["gmsh", "--version"],
    "palace": ["palace", "--version"],
    "FreeFem++": ["FreeFem++", "-v", "0", "-ns", "-nw"],
}

EIGENMODE = Pipeline(
    stages=[
        Stage("geometry", make_geometry, section="geometry"),
        Stage("mesh", make_mesh, section="mesh", upstream=["geometry"]),
        Stage("solve", solve, section="solver", upstream=["mesh", "geometry"]),
    ],
    tools=TOOLS,
)
