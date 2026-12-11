"""simflow: study-first workflow for staged FEM simulations.

Installed once (e.g. into your conda env). Projects are plain folders with a
simflow.toml; their pipeline code is found via `code_paths`, never installed.
"""
__version__ = "0.3.0"

from .study import Pipeline, Stage, Study
from .runner import clean, orphans, plan, prototype, run_one, run_study
from .index import all_runs, all_studies, build_studies_index, build_study_index
from .project import find_root
from .env import run_cmd_logged as run_cmd

__all__ = ["Pipeline", "Stage", "Study", "clean", "orphans", "plan", "prototype", "run_one",
           "run_study", "all_runs", "all_studies", "build_studies_index", "build_study_index",
           "find_root", "run_cmd", "__version__"]
