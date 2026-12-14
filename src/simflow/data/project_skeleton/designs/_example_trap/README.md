---
id: {{id}}
title: {{title}}
status: active           # draft | active | obsolete | abandoned
created: {{created}}
tags: [example]
parent:
related: []
---

# {{id}} — {{title}}

## Purpose
The skeleton's example: a round trap electrode in an opening of a ground plane, on a
wafer. The example capacitance studies simulate it (`templates/configs/design/example_trap.yaml`).

## Variants
- `default`: radius 2, gap 1, size 20 (µm)
- `wide_gap`: gap 2

## Notes
- Anchors: `trap` (centre of the trap) and `gnd` (on the ground plane); the mesh config
  picks electrodes by them.
- `simflow design build {{id}}` writes GDS and previews with the default process
  (`assets/processes/example.yaml`).
