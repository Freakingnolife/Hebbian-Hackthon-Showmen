"""Refine where a part is: Gemini says WHAT and roughly where; OpenCV finds exactly where.

The mat is printed in greys only, so a part stands out by its colour. Around Gemini's point we
take the coloured patch it landed on and use the patch's centre, read at half the part's height
(a part seen from above shows its top and a little of its sides). If the patch looks wrong (too
small, too big, or far from Gemini's point, e.g. a grey part or a part inside the coloured tray),
Gemini's own point is kept, so this can only help.
"""

from __future__ import annotations

import math

import cv2
import numpy as np

from showme.table import TableMap

WINDOW_M = 0.05        # look this far around Gemini's point
MAX_SHIFT_M = 0.025    # a refined centre further than this from Gemini's point is not trusted
MIN_SIDE_M = 0.015     # a patch smaller than 1.5 cm across is noise
MAX_SIDE_M = 0.08      # a patch bigger than 8 cm across is the tray or two parts touching
CHROMA = 30            # how colourful a pixel must be to count as "not mat"


def refine(rgb: np.ndarray, tm: TableMap, x: float, y: float, height: float) -> tuple[float, float, str]:
    """Refined table position of the part Gemini pointed at near (x, y), and why it was or wasn't changed."""
    u0, v0 = tm.table_to_pixel_at(x, y, height)
    ux, vx = tm.table_to_pixel_at(x + WINDOW_M, y, height)
    r = max(8, int(math.hypot(ux - u0, vx - v0)))
    px_per_m = r / WINDOW_M
    h, w = rgb.shape[:2]
    top, left = max(0, int(v0) - r), max(0, int(u0) - r)
    crop = rgb[top:min(h, int(v0) + r), left:min(w, int(u0) + r)].astype(int)
    if crop.size == 0:
        return x, y, "kept: point outside the photo"
    colourful = ((crop.max(axis=2) - crop.min(axis=2)) > CHROMA).astype(np.uint8)
    colourful = cv2.morphologyEx(colourful, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    count, labels, stats, centres = cv2.connectedComponentsWithStats(colourful)
    if count < 2:
        return x, y, "kept: no coloured patch there (grey or white part?)"
    here = (int(v0) - top, int(u0) - left)
    label = labels[here] if 0 <= here[0] < labels.shape[0] and 0 <= here[1] < labels.shape[1] else 0
    if label == 0:  # Gemini's point just misses the patch: take the nearest one
        label = 1 + int(np.argmin([math.dist(c, (here[1], here[0])) for c in centres[1:]]))
    side = max(stats[label, cv2.CC_STAT_WIDTH], stats[label, cv2.CC_STAT_HEIGHT]) / px_per_m
    if not MIN_SIDE_M <= side <= MAX_SIDE_M:
        return x, y, f"kept: patch {side * 100:.1f} cm across doesn't look like one part"
    cu, cv = centres[label]
    rx, ry = tm.pixel_to_table(cu + left, cv + top, height / 2)
    shift = math.dist((rx, ry), (x, y))
    if shift > MAX_SHIFT_M:
        return x, y, f"kept: the patch centre is {shift * 1000:.0f} mm away"
    return round(rx, 4), round(ry, 4), f"refined by {shift * 1000:.0f} mm"
