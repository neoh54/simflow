---
id: {{id}}
title: {{title}}
status: draft            # draft | active | obsolete | abandoned
created: {{created}}
tags: [{{tags}}]
parent: {{parent}}             # the design this was forked from, if any
related: []              # e.g. studies that simulate it: [S012]
---

# {{id}} — {{title}}

## Purpose
<!-- What is this design for? What should it demonstrate or test? -->

## Changes vs parent
<!-- If forked: what changed and why. -->

## Variants
<!-- One line per entry in variants.yaml: what it varies and why. -->

## Notes
<!-- Decisions, problems found in builds or simulations, links to tapeouts. -->

---
- `design.py`: `build(**params)` returns the layout. Keep it pure: no file writes, no
  globals, the same params give the same layout. Shared pieces go in `components/`.
- Iterate in `design.ipynb`; move what settles into `design.py`. Tapeouts and studies only
  use builders in `.py` files.
- `simflow design build {{id}}` writes `build/<variant>.gds` and `.png` (not in git).
- For a structural change you'll want to compare against this one, fork it:
  `simflow design fork {{id}} "new title"`.
