"""Reusable pieces for this project's designs (units: um)."""
from zeroheliumkit import Circle, Layer, Square


def ground_plane_with_trap(size: float, radius: float, gap: float) -> Layer:
    """Metal layer `top`: a square ground plane with a round opening, and a round trap
    electrode in it."""
    top = Layer("top", Square(size))
    top.cut(Circle(radius + gap))
    top.add(Circle(radius))
    return top
