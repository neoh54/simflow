---
id: {{id}}
title: {{title}}
status: draft            # draft | released | fabricated | measured | abandoned
created: {{created}}
tags: [{{tags}}]
process: {{process}}            # assets/processes/<name>.yaml (also set in tapeout.yaml)
fab:                     # fab / run name
submitted:               # date sent to fab
parent:                  # the tapeout this was forked from, if any
related: []              # designs and studies, e.g. [D001, S012]
---

# {{id}} — {{title}}

## Purpose
<!-- What does this tapeout test? Which questions should its measurements answer? -->

## Dies
<!-- One line per die in tapeout.yaml: what is on it and why. -->

## Notes
<!-- Fab communication, deviations, what went wrong. -->

---
- `tapeout.yaml`: the process and the dies (a frame + placements of design variants).
  Refer to a die as `{{id}}-A`, a placement as `{{id}}-A/q1`.
- `simflow tapeout check {{id}}` lists every problem (references, anchors, placement,
  process rules, cell names) without writing anything.
- `simflow tapeout build {{id}} [die]` writes `build/<die>.gds` and a labeled `.png`
  (not in git); check the previews before releasing.
