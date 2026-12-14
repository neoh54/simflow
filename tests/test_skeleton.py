"""The project skeleton's own regression test, run inside a freshly generated project.

The skeleton's tests/ contain {{placeholders}} until `init_project` fills them, so pytest
can't collect them from src/simflow/data/ directly.
"""
import os
import subprocess
import sys

from simflow.scaffold import init_project


def test_generated_project_tests_pass(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMFLOW_HOME", str(tmp_path / "home"))   # init_project registers it
    root = init_project(tmp_path / "Proj" / "sim", "Proj", "P-S")
    env = dict(os.environ)
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"],
                       cwd=root, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
