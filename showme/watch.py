"""Watching the overhead camera for a person's hands: teaching with photos, and pointing.

Both work by comparing each new frame with a still picture of the mat (OpenCV only, no hand
model): what differs from it is the person's hand and arm, or a part they moved.

  capture_demo  BEFORE is the last still picture before anything moves; AFTER is taken once
                the mat has been still for STILL_S again and differs from BEFORE (a person
                sorted parts with their own hands in between).
  watch_point   the person points with one finger: the fingertip is the point of the hand
                furthest from where the arm comes into the picture. Held still for HOLD_S, it
                is a point on the table.
"""

import asyncio
import io
import itertools
import time
from collections.abc import Callable

import cv2
import numpy as np
from PIL import Image

from showme.table import TableMap, in_zone

FPS = 5.0               # frames a second while watching
STILL_S = 2.0           # the mat must be this still before AFTER is taken
HOLD_S = 1.0            # a fingertip held this long is a point
STILL_DIFF = 2.0        # mean grey change between frames (0-255) below which the picture is still
CHANGE_DIFF = 40        # per-pixel colour change (0-255) that counts as "something is there"
CHROMA_DIFF = 30        # change in hue mix (0-255) that counts as a hand, not a shadow
MIN_HAND = 0.0008       # the smallest hand worth reading, as a share of the picture: a finger
                        # over the mat alone, when the arm is over a table close to skin colour
MIN_CHANGE = 0.002      # a change smaller than this share of the picture is noise
HOLD_MM = 15            # the fingertip may wander this much while held
WIDTH = 480             # frames are compared at this width


def to_rgb(jpeg: bytes) -> np.ndarray:
    return np.array(Image.open(io.BytesIO(jpeg)).convert("RGB"))


def _small(rgb: np.ndarray) -> np.ndarray:
    scale = WIDTH / rgb.shape[1]
    small = cv2.resize(rgb, (WIDTH, round(rgb.shape[0] * scale)), interpolation=cv2.INTER_AREA)
    return cv2.GaussianBlur(small, (5, 5), 0).astype(np.int16)


def frame_change(a: np.ndarray, b: np.ndarray) -> float:
    """How much two frames differ: mean grey change, 0-255."""
    return float(np.abs(_small(a).mean(axis=2) - _small(b).mean(axis=2)).mean())


def change_mask(frame: np.ndarray, reference: np.ndarray) -> np.ndarray:
    """Where the frame differs from the reference (at WIDTH, cleaned of specks)."""
    diff = np.abs(_small(frame) - _small(reference)).max(axis=2)
    mask = (diff > CHANGE_DIFF).astype(np.uint8)
    return cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))


def changed_spots(before: np.ndarray, after: np.ndarray, table_map: TableMap, table: dict) -> list[dict]:
    """The places where parts left or arrived between two photos: [{pixel, xy, size}], biggest
    first. Used to ring the changes for Gemini; Gemini decides what they mean."""
    mask = change_mask(after, before)
    scale = before.shape[1] / mask.shape[1]
    n, _, stats, centroids = cv2.connectedComponentsWithStats(mask)
    spots = []
    x0, y0 = table["ok_zone"]["xy"]  # how many (small) pixels a part spans, near the middle of the mat
    part_px = np.hypot(*np.subtract(table_map.table_to_pixel(x0 + table["block_height"], y0),
                                    table_map.table_to_pixel(x0, y0))) / scale
    for i in range(1, n):
        if stats[i, cv2.CC_STAT_AREA] < (0.25 * part_px) ** 2:
            continue
        u, v = centroids[i] * scale
        # A part is colourful on the grey mat: where the colour was, a part was taken from;
        # where it is now, a part was put down.
        r = max(3, round(part_px * scale / 3))
        colour = [float(cv2.cvtColor(img[max(0, round(v) - r):round(v) + r, max(0, round(u) - r):round(u) + r],
                                     cv2.COLOR_RGB2HSV)[..., 1].mean()) for img in (before, after)]
        spots.append({"pixel": (float(u), float(v)), "xy": table_map.pixel_to_table(u, v, table["block_height"]),
                      "size": int(stats[i, cv2.CC_STAT_AREA]),
                      "kind": "taken from" if colour[0] > colour[1] else "put down"})
    return sorted(spots, key=lambda s: -s["size"])


async def still_threshold(grab: Callable, frames: int = 4) -> float:
    """How much frames of an unchanging mat differ on this camera (noise, flicker), times 3:
    below that the picture counts as still. Never below STILL_DIFF."""
    shots = []
    for _ in range(frames):
        shots.append(to_rgb(await grab()))
        await asyncio.sleep(1 / FPS)
    noise = max(frame_change(a, b) for a, b in itertools.pairwise(shots))
    return max(STILL_DIFF, 3 * noise)


async def capture_demo(grab: Callable, say: Callable[[str], None] = print,
                       stop: Callable[[], bool] = lambda: False,
                       watching: asyncio.Event | None = None) -> tuple[bytes, bytes]:
    """(BEFORE jpeg, AFTER jpeg) of a person sorting parts by hand. grab() returns a jpeg.
    watching is set once BEFORE is taken and the camera is watching for movement."""
    still = await still_threshold(grab)
    before = await grab()
    say("Watching the mat. Sort the parts with your hands when you're ready.")
    if watching is not None:
        watching.set()
    still_since, previous = time.monotonic(), to_rgb(before)
    moved = False
    while not stop():
        await asyncio.sleep(1 / FPS)
        jpeg = await grab()
        rgb = to_rgb(jpeg)
        if frame_change(rgb, previous) > still:
            if not moved:
                say("Saw movement: carry on, I take the AFTER photo once the mat is still.")
            moved, still_since = True, time.monotonic()
        elif not moved:
            before, still_since = jpeg, time.monotonic()  # still and nothing yet: keep BEFORE fresh
        elif time.monotonic() - still_since >= STILL_S:
            if change_mask(rgb, to_rgb(before)).mean() >= MIN_CHANGE:
                return before, jpeg
            say("The mat looks the same as before: still watching.")
            before, moved = jpeg, False
        previous = rgb
    raise asyncio.CancelledError


def colour_change_mask(frame: np.ndarray, reference: np.ndarray) -> np.ndarray:
    """Where the frame's colour differs from the reference, ignoring shadows: a shadow darkens
    the grey mat but leaves its colour; a hand (skin) changes it."""
    a, b = _small(frame).astype(np.float32), _small(reference).astype(np.float32)
    ca = a / (a.sum(axis=2, keepdims=True) + 1)
    cb = b / (b.sum(axis=2, keepdims=True) + 1)
    chroma = np.abs(ca - cb).sum(axis=2) * 255
    bright = a.mean(axis=2) > 25  # chroma is noise in near-black pixels
    mask = ((chroma > CHROMA_DIFF) & bright).astype(np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    return cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))


def fingertip(frame: np.ndarray, reference: np.ndarray) -> tuple[float, float] | None:
    """The pixel of a pointing fingertip, or None when no hand is in the picture.

    The hand is the biggest change in colour from the still picture (shadows don't count). It
    is long, finger first: the fingertip is the end of its long axis further from the
    picture's edge, since people reach in from outside.
    """
    mask = colour_change_mask(frame, reference)
    h, w = mask.shape
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
    if n < 2:
        return None
    best = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    if stats[best, cv2.CC_STAT_AREA] < MIN_HAND * h * w:
        return None
    ys, xs = np.nonzero(labels == best)
    pts = np.stack([xs, ys], axis=1).astype(np.float32)
    centre = pts.mean(axis=0)
    axis = np.linalg.svd(pts - centre, full_matrices=False)[2][0]
    along = (pts - centre) @ axis
    ends = [pts[np.argmin(along)], pts[np.argmax(along)]]
    inward = [min(p[0], p[1], w - 1 - p[0], h - 1 - p[1]) for p in ends]  # distance to the picture's edge
    tip = ends[int(np.argmax(inward))]
    scale = frame.shape[1] / w
    return float(tip[0] * scale), float(tip[1] * scale)


async def watch_point(grab: Callable, reference: np.ndarray, table_map: TableMap, height: float = 0.0,
                      away_from: tuple[float, float] | None = None, away_m: float = 0.05,
                      stop: Callable[[], bool] = lambda: False) -> tuple[float, float, tuple[float, float]]:
    """Wait for a fingertip held still for HOLD_S: (x, y) on the table and its pixel. With
    away_from, only a point at least away_m from it counts (the second point of a pair)."""
    held: list[tuple[float, float, float, tuple[float, float]]] = []
    while not stop():
        await asyncio.sleep(1 / FPS)
        tip = fingertip(to_rgb(await grab()), reference)
        if tip is None:
            held.clear()
            continue
        x, y = table_map.pixel_to_table(*tip, height)
        if away_from is not None and np.hypot(x - away_from[0], y - away_from[1]) < away_m:
            held.clear()
            continue
        now = time.monotonic()
        held = [h for h in held if np.hypot(h[1] - x, h[2] - y) * 1000 <= HOLD_MM]
        held.append((now, x, y, tip))
        if now - held[0][0] >= HOLD_S:
            xs, ys = [h[1] for h in held], [h[2] for h in held]
            return float(np.mean(xs)), float(np.mean(ys)), tip
    raise asyncio.CancelledError


def area_at(x: float, y: float, table: dict) -> str | None:
    """Which marked area of the mat a table point is in (the A4 practice mat has only OK)."""
    zones = []
    if "tray" in table:
        tray = table["tray"]
        zones.append(("reject tray", {"xy": tray["xy"], "half": tray["inner"] / 2 + tray["wall"] + 0.01}))
    zones += [(name, table[key]) for name, key in (("OK area", "ok_zone"), ("NEW PARTS area", "new_zone")) if key in table]
    for name, zone in zones:
        if in_zone(x, y, {"xy": zone["xy"], "half": zone["half"]}):
            return name
    return None
