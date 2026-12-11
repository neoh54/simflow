"""Write a SLURM array job for all pending runs of a study into <study>/jobs/."""
from __future__ import annotations

import json
import time

from .project import settings
from .runner import plan
from .study import Study

TEMPLATE = """#!/bin/bash
#SBATCH --job-name={job}
#SBATCH --array=1-{n}%{max_parallel}
#SBATCH --output={jobs}/%A_%a.out
#SBATCH --time={time}
#SBATCH --nodes=1
#SBATCH --ntasks={ntasks}
#SBATCH --cpus-per-task={cpus}
{extra}
# One array task = one run folder. Each task writes only inside its own folder.
RUN=$(sed -n "${{SLURM_ARRAY_TASK_ID}}p" {todo})
echo "run: $RUN  host: $(hostname)"
cd {root}
{setup}
simflow run-one "$RUN"
"""


def write_slurm(study: Study, include_failed: bool = True) -> tuple[str, int]:
    s = settings(study.root)["slurm"]
    planned = plan(study)  # creates folders for new points
    todo = [p["run_dir"] for p in planned
            if p["status"] in ("new", "planned") or (include_failed and p["status"] == "failed")]
    jobs = study.path / "jobs"
    jobs.mkdir(exist_ok=True)
    ts = time.strftime("%Y%m%d-%H%M%S")
    todo_f = jobs / f"{ts}_todo.txt"
    todo_f.write_text("\n".join(str(p) for p in todo) + "\n")
    extra = "\n".join(f"#SBATCH {x}" for x in s.get("extra", []))
    script = TEMPLATE.format(job=study.name.split("_")[0], n=max(len(todo), 1),
                             max_parallel=s.get("max_parallel", 20), jobs=jobs,
                             time=s.get("time", "04:00:00"), ntasks=s.get("ntasks", 8),
                             cpus=s.get("cpus_per_task", 1), extra=extra, todo=todo_f, root=study.root,
                             setup=s.get("setup", "# module load palace  /  source .venv/bin/activate"))
    sh = jobs / f"{ts}_array.sh"
    sh.write_text(script)
    (jobs / f"{ts}_meta.json").write_text(json.dumps({"n": len(todo), "created": ts}, indent=2))
    return str(sh), len(todo)
