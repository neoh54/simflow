"""Frame builders of {{id}}. A frame builder returns a Structure with anchors (`center`,
corners) and a `_usable` layer: the area placements must stay inside. ZHK's `frame` draws
the outline, dicing lanes, corner markers and a label, on layers `frame` and `label`.
Shared frames can live in components/ instead: builder "components.frames:frame_std".
"""
from zeroheliumkit.design.frames import frame


def frame_std(size=(5000, 5000), lane=100, marker_size=100, label=None, label_height=50):
    """A die with dicing lanes, corner crosses and a label along the bottom edge (um)."""
    text = {"text": label, "height": label_height} if label else None
    return frame(size, lane, label=text, marker_size=marker_size)
