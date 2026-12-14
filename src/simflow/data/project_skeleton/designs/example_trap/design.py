"""Example design: a round trap electrode in an opening of a ground plane, on a wafer.

build(**params) -> Structure. Layers: `wafer`, `top`. Anchors: `trap` (centre of the
trap), `gnd` (on the ground plane), used by the mesh config to pick the electrodes.
"""
from zeroheliumkit import Anchor, Layer, Square, Structure

from components.electrodes import ground_plane_with_trap


def build(radius: float = 2.0, gap: float = 1.0, size: float = 20.0) -> Structure:
    d = Structure()
    d.add(Layer("wafer", Square(size)))
    d.add(ground_plane_with_trap(size, radius, gap))
    d.anchors.add([Anchor((0, 0), 0, "trap"), Anchor((size / 2 - 1, 0), 0, "gnd")])
    return d
