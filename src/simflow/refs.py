"""References from study configs to design records and released tapeout placements.

A config section (e.g. `design`) may name a design instead of a builder:

    design: {ref: CQ-D007, variant: wide_gap}         # the current source of a design
    design: {ref: "CQ-D007:wide_gap", params: {gap: 4}}   # params override the variant's
    design: {ref: CQ-T003-A/q1}                       # exactly what was fabricated

When the study is composed this becomes what a design stage takes:

    builder: designs/CQ-D007_…/design.py:build        # relative to the stage's _root
    params: {...}                                     # the variant's (+ overrides): hashed
    _ref: CQ-D007:wide_gap                            # recorded, not hashed
    _source: tapeouts/CQ-T003_…/release/source        # released refs only: the stage's _root

So the config hash sees the params and the stage fingerprint sees the code. A released
reference uses the frozen source and the params recorded in the release manifest, so it
never changes when the live design or components/ do. `ref` can be swept like any key.
"""
from __future__ import annotations

from pathlib import Path

import yaml

from .records import find_record, parse_ref


class RefError(ValueError):
    pass


def _merge(a: dict, b: dict) -> dict:
    out = dict(a)
    for k, v in b.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def resolve_section(root: Path, section: dict, where: str = "") -> dict:
    """A section with `ref:` -> builder/params/_ref(/_source). Other keys are kept."""
    from .design import Design, VariantError

    sec = dict(section)
    raw = sec.pop("ref")
    variant = sec.pop("variant", None)
    override = sec.pop("params", None) or {}
    if "builder" in sec or "pickle" in sec:
        raise RefError(f"{where}: give either `ref` or `builder`/`pickle`, not both")
    try:
        r = parse_ref(root, str(raw))
    except ValueError as e:
        raise RefError(f"{where}.ref: {e}") from None

    if r.kind == "design":
        if r.variant and variant and r.variant != variant:
            raise RefError(f"{where}: ref {raw!r} and variant {variant!r} disagree")
        variant = r.variant or variant or "default"
        try:
            d = Design(find_record(root, "design", r.id))
            params = d.params(variant)
        except (FileNotFoundError, VariantError) as e:
            raise RefError(f"{where}.ref {raw!r}: {e}") from None
        return {**sec, "builder": d.builder, "params": _merge(params, override),
                "_ref": f"{d.id}:{variant}"}

    if r.kind == "tapeout":
        if not r.placement:
            raise RefError(f"{where}.ref {raw!r}: name a placement, e.g. {r.id}-A/q1")
        if variant or override:
            raise RefError(f"{where}.ref {raw!r}: a released placement is exactly what was "
                           f"fabricated; `variant` and `params` can't change it (refer to the "
                           f"design instead)")
        try:
            folder = find_record(root, "tapeout", r.id)
        except FileNotFoundError as e:
            raise RefError(f"{where}.ref {raw!r}: {e}") from None
        mf = folder / "release" / "manifest.yaml"
        if not mf.exists():
            raise RefError(f"{where}.ref {raw!r}: {r.id} is not released; refer to the design "
                           f"(e.g. ref: <design ID>:<variant>) until it is")
        m = yaml.safe_load(mf.read_text())
        die = (m.get("dies") or {}).get(r.die)
        if die is None:
            raise RefError(f"{where}.ref {raw!r}: {r.id} has no die {r.die!r} "
                           f"(dies: {', '.join(m.get('dies') or {})})")
        p = (die.get("placements") or {}).get(r.placement)
        if p is None:
            raise RefError(f"{where}.ref {raw!r}: die {r.die} has no placement {r.placement!r} "
                           f"(placements: {', '.join(die.get('placements') or {})})")
        source = folder / "release" / "source"
        dfolder = find_record(source, "design", p["design"]) if (source / "simflow.toml").exists() \
            else None
        if dfolder is None:
            raise RefError(f"{where}.ref {raw!r}: the frozen source of {r.id} is missing")
        return {**sec, "builder": f"{dfolder.relative_to(source).as_posix()}/design.py:build",
                "params": p.get("params") or {}, "_ref": str(r),
                "_source": source.relative_to(root).as_posix()}

    raise RefError(f"{where}.ref {raw!r}: refer to a design (CQ-D007:variant) or a released "
                   f"placement (CQ-T003-A/q1), not a {r.kind}")


def resolve_refs(root: Path, cfg: dict) -> dict:
    """Resolve every top-level section that has a `ref` key."""
    return {k: (resolve_section(root, v, k) if isinstance(v, dict) and "ref" in v else v)
            for k, v in cfg.items()}


__all__ = ["RefError", "resolve_refs", "resolve_section"]
