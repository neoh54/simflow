"""Record machinery shared by studies, designs and tapeouts: per-kind IDs, finding records,
references, data_root, per-kind indexes."""
import re

import pytest

from simflow import Study, parse_ref
from simflow.cli import main
from simflow.index import build_index
from simflow.project import settings
from simflow.records import find_record, new_record, next_id, record_dirs
from simflow.scaffold import init_project, new_study


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMFLOW_HOME", str(tmp_path / "home"))
    r = init_project(tmp_path / "P" / "sim", "P", "CQ-S", register=False)
    monkeypatch.chdir(r)
    yield r
    settings.cache_clear()


def _set(root, **keys):
    """Set top-level simflow.toml keys (replacing the line, or adding it before [slurm])."""
    f = root / "simflow.toml"
    lines = f.read_text().splitlines()
    for k, v in keys.items():
        new = f"{k} = {v!r}".replace("'", '"')
        i = next((i for i, l in enumerate(lines) if re.match(rf"#? ?{k} =", l)), None)
        if i is None:
            i = lines.index("[slurm]")
            lines.insert(i, new)
        else:
            lines[i] = new
    f.write_text("\n".join(lines) + "\n")
    settings.cache_clear()


def _add_table(root, text):
    f = root / "simflow.toml"
    f.write_text(f.read_text() + text)
    settings.cache_clear()


def _design(root, title):
    """A stand-in design record (Phase 4 adds the real template)."""
    tpl = root.parent / "_tpl"
    tpl.mkdir(exist_ok=True)
    (tpl / "design.py").write_text("def build(): ...\n")
    (tpl / "README.md").write_text("---\nid: {{id}}\ntitle: \"{{title}}\"\nstatus: draft\n"
                                   "created: {{created}}\nparent: CQ-D001\nprocess: nb_v2\n---\n")
    return new_record(root, "design", tpl, title)


def test_ids_per_kind(root):
    assert settings(root)["ids"] == {"study": "CQ-S", "design": "CQ-D", "tapeout": "CQ-T"}
    example, = record_dirs(root, "design")                # the skeleton's example design
    assert example.name.startswith("CQ-D001_")
    assert next_id(root, "study") == "CQ-S001" and next_id(root, "design") == "CQ-D002"
    d1, d2 = _design(root, "Trap A"), _design(root, "Trap B")
    assert [d.name.split("_")[0] for d in (d1, d2)] == ["CQ-D002", "CQ-D003"]
    assert next_id(root, "study") == "CQ-S001"            # kinds count separately
    (d2 / "design.py").unlink()                           # no longer a record ...
    assert next_id(root, "design") == "CQ-D004"           # ... but its ID is never reused
    assert record_dirs(root, "design") == [example, d1]


def test_ids_table_and_clashes(root):
    _add_table(root, "\n[ids]\ndesign = \"CHIP-\"\n")
    assert settings(root)["ids"] == {"study": "CQ-S", "design": "CHIP-", "tapeout": "CQ-T"}
    assert _design(root, "x").name.startswith("CHIP-001_")
    _add_table(root, "tapeout = \"CHIP-\"\n")
    with pytest.raises(ValueError, match="must differ"):
        settings(root)


def test_find_record_and_open(root):
    f = new_study(root, "toy_sweep", "gap vs length")
    for ref in ("CQ-S001", "S001", "001", "1", f, str(f)):
        assert find_record(root, "study", ref) == f
        assert Study.open(ref).path == f
    assert Study.open("1").id == "CQ-S001"
    with pytest.raises(FileNotFoundError, match="0 matches"):
        find_record(root, "study", "S002")


def test_parse_ref(root):
    r = parse_ref(root, "CQ-T003-A/q1")
    assert (r.kind, r.id, r.die, r.placement) == ("tapeout", "CQ-T003", "A", "q1")
    assert str(r) == "CQ-T003-A/q1"
    r = parse_ref(root, "CQ-D007:wide_gap")
    assert (r.kind, r.id, r.variant) == ("design", "CQ-D007", "wide_gap")
    assert parse_ref(root, "CQ-S012").kind == "study"
    for bad, msg in [("CQ-D007-A", "belong to tapeouts"), ("CQ-T003:v", "belong to designs"),
                     ("XX-D001", "ID prefixes"), ("CQ-S012/r1", "belong to tapeouts")]:
        with pytest.raises(ValueError, match=msg):
            parse_ref(root, bad)


def test_data_root_and_runs_root_alias(root, tmp_path):
    _set(root, data_root=str(tmp_path / "big"))
    f = new_study(root, "toy_sweep", "on big disk")
    assert (f / "runs").is_symlink()
    assert (f / "runs").resolve() == (tmp_path / "big" / "studies" / f.name / "runs").resolve()

    _set(root, data_root="", runs_root=str(tmp_path / "old"))        # older setting still works
    f = new_study(root, "toy_sweep", "old style")
    assert (f / "runs").resolve() == (tmp_path / "old" / "P" / f.name).resolve()

    _set(root, data_root="../data")                                  # relative to the root;
    f = new_study(root, "toy_sweep", "relative")                     # wins over runs_root
    assert (f / "runs").resolve() == (root.parent / "data" / "studies" / f.name / "runs").resolve()


def test_indexes_per_kind(root, capsys):
    assert len(build_index(root, "tapeout")) == 0
    assert not (root / "tapeouts").exists()               # nothing to list: nothing written
    _design(root, "Trap A")
    df = build_index(root, "design")
    assert df.select("id", "parent", "process").row(1) == ("CQ-D002", "CQ-D001", "nb_v2")
    md = (root / "designs" / "INDEX.md").read_text()
    assert "| Parent | Variants |" in md and "[CQ-D002](CQ-D002_" in md

    new_study(root, "toy_sweep", "a study")
    assert main(["list", "--kind", "design"]) == 0
    out = capsys.readouterr().out
    assert "CQ-D002" in out and "CQ-S001" not in out
    assert main(["list"]) == 0
    assert "CQ-S001" in capsys.readouterr().out
    assert main(["list", "--kind", "tapeout"]) == 0
    assert "no tapeouts" in capsys.readouterr().out
    assert main(["index"]) == 0
    assert "design: 2 record(s)" in capsys.readouterr().out
    assert (root / "studies" / "INDEX.md").exists()
