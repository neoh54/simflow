"""simflow: records for a chip research project (simulation studies, designs, tapeouts).

Installed once (e.g. into your conda env). Projects are plain folders with a
simflow.toml; their pipeline code is found via `code_paths`, never installed.
"""
__version__ = "0.5.0"

from .study import Pipeline, Stage, Study
from .runner import clean, orphans, plan, prototype, run_one, run_study
from .index import (all_records, all_runs, all_studies, build_index, build_studies_index,
                    build_study_index)
from .records import Record, Ref, parse_ref
from .design import Design
from .tapeout import Tapeout
from .project import find_root
from .env import run_cmd_logged as run_cmd

__all__ = ["Pipeline", "Stage", "Study", "clean", "orphans", "plan", "prototype", "run_one",
           "run_study", "Design", "Tapeout", "Record", "Ref", "parse_ref", "all_records", "all_runs", "all_studies", "build_index", "build_studies_index", "build_study_index",
           "find_root", "run_cmd", "__version__"]
