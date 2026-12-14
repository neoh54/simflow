"""{{id}} — {{title}}

build(**params) -> Structure. Pure: no file writes, no globals; the same params give the
same layout. Use logical layer names (`top`, `wafer`, ...): GDS numbers come from the
process (assets/processes/). Name the anchors tapeouts will place it by.
"""
from zeroheliumkit import Anchor, Layer, Square, Structure


def build(size: float = 100.0) -> Structure:
    d = Structure()
    d.add(Layer("top", Square(size)))
    d.anchors.add([Anchor((0, 0), 0, "center")])
    return d
