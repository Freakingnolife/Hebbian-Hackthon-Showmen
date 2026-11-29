"""The table: settings from table.json, and turning overhead-camera pixels into table positions.

Four black-and-white ArUco markers are printed on the mat at known table positions.
OpenCV finds each one by its ID with all 4 corners, so we get 16 known points and fit a
homography (a 3x3 matrix) that maps any pixel on the table plane to a table position in
metres. Two visible markers are enough, so the arm can hide one. No colour needed: a
black-and-white print works, and lighting matters much less than with coloured dots.
The same code works on the simulator and the real table.
"""

import json
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

TABLE_FILE = Path(__file__).resolve().parent.parent / "table.json"


def load_table(path: Path = TABLE_FILE) -> dict:
    return json.loads(path.read_text())


def gripper_for(description: str, table: dict) -> tuple[str, float]:
    """(gripper name, fixed jaw's distance from RUA's tool point) for the station's arm.

    The station's description names the soft gripper; anything else is the stock jaws.
    """
    grippers = table.get("grippers", {})
    for name, g in grippers.items():
        if g.get("station_says") and g["station_says"] in (description or ""):
            return name, g["fixed_jaw_from_tool"]
    return "stock", grippers.get("stock", {}).get("fixed_jaw_from_tool", 0.0)


def marker_corners(table: dict, marker_id: int) -> np.ndarray:
    """4x2 table positions (m) of a marker's corners in ArUco order: top-left, top-right,
    bottom-right, bottom-left as printed. Printed 'up' points away from the arm (+x) and
    the page's right is the arm's right (-y)."""
    m = table["markers"]
    cx, cy = m["centres"][str(marker_id)]
    h = m["size"] / 2
    return np.array([(cx + h, cy + h), (cx + h, cy - h), (cx - h, cy - h), (cx - h, cy + h)])


def aruco_dictionary(table: dict):
    return cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, table["markers"]["dictionary"]))


def find_markers(rgb: np.ndarray, table: dict) -> dict[int, np.ndarray]:
    """Marker ID -> 4x2 pixel corners, for the mat's markers seen in the image."""
    params = cv2.aruco.DetectorParameters()
    params.cornerRefinementMethod = cv2.aruco.CORNER_REFINE_SUBPIX
    detector = cv2.aruco.ArucoDetector(aruco_dictionary(table), params)
    corners, ids, _ = detector.detectMarkers(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY))
    wanted = {int(k) for k in table["markers"]["centres"]}
    found = {} if ids is None else {int(i): c.reshape(4, 2) for i, c in zip(ids.flatten(), corners)}
    found = {i: c for i, c in found.items() if i in wanted}
    if len(found) < 2:
        raise ValueError(f"Can see {len(found)} of the 4 mat markers; need at least 2. "
                         "Check the whole mat is in the camera view, flat and not in glare.")
    return found


def homography(src, dst) -> np.ndarray:
    """The 3x3 matrix H with dst ~ H @ src, from 4 or more point pairs."""
    h, _ = cv2.findHomography(np.asarray(src, np.float64), np.asarray(dst, np.float64), 0)
    return h / h[2, 2]


def _apply(h: np.ndarray, x: float, y: float) -> tuple[float, float]:
    p = h @ np.array([x, y, 1.0])
    return float(p[0] / p[2]), float(p[1] / p[2])


@dataclass
class TableMap:
    """Pixel <-> table position for one camera placement."""

    to_table: np.ndarray
    to_pixel: np.ndarray
    camera_xy: tuple[float, float]
    camera_height: float
    width: int
    height: int

    @classmethod
    def from_image(cls, rgb: np.ndarray, table: dict | None = None) -> "TableMap":
        table = table or load_table()
        found = find_markers(rgb, table)
        pixels = np.vstack(list(found.values()))
        spots = np.vstack([marker_corners(table, i) for i in found])
        return cls(to_table=homography(pixels, spots), to_pixel=homography(spots, pixels),
                   camera_xy=tuple(table["camera_xy"]), camera_height=float(table["camera_height"]),
                   width=rgb.shape[1], height=rgb.shape[0])

    def pixel_to_table(self, u: float, v: float, object_height: float = 0.0) -> tuple[float, float]:
        """Table position under pixel (u, v).

        A point seen on top of an object `object_height` tall looks further from the
        spot below the camera than it is; this pulls it back (parallax correction).
        """
        x, y = _apply(self.to_table, u, v)
        k = 1 - object_height / self.camera_height
        cx, cy = self.camera_xy
        return cx + (x - cx) * k, cy + (y - cy) * k

    def table_to_pixel(self, x: float, y: float) -> tuple[float, float]:
        return _apply(self.to_pixel, x, y)

    def table_to_pixel_at(self, x: float, y: float, height: float = 0.0) -> tuple[float, float]:
        """Pixel where a point `height` above table position (x, y) appears in the photo: the
        reverse of pixel_to_table, so the top of a part is drawn where the camera sees it."""
        k = 1 - height / self.camera_height
        cx, cy = self.camera_xy
        return self.table_to_pixel(cx + (x - cx) / k, cy + (y - cy) / k)

    def point_to_table(self, point_yx_1000: list[float], object_height: float = 0.0) -> tuple[float, float]:
        """Gemini's [y, x] point, each 0-1000 across the image, to a table position."""
        y, x = point_yx_1000
        return self.pixel_to_table(x / 1000 * self.width, y / 1000 * self.height, object_height)


def square_slots(xy, half: float, part: float, margin: float) -> list[tuple[float, float]]:
    """Four spots in a square area, 2 x 2, each holding one part (side `part`) without touching
    the others, `margin` in from the edge. Any place that takes several parts uses these, so
    parts never land on top of each other."""
    (x, y), d = xy, half - part / 2 - margin
    return [(round(x - d, 4), round(y + d, 4)), (round(x - d, 4), round(y - d, 4)),
            (round(x + d, 4), round(y + d, 4)), (round(x + d, 4), round(y - d, 4))]


def zone_half(zone: dict) -> tuple[float, float]:
    """An area's half size (x, y): "half" is one number for a square, or [x, y]."""
    half = zone["half"]
    return (half, half) if isinstance(half, (int, float)) else (half[0], half[1])


def in_zone(x: float, y: float, zone: dict) -> bool:
    hx, hy = zone_half(zone)
    return abs(x - zone["xy"][0]) <= hx and abs(y - zone["xy"][1]) <= hy


def row_slots(zone: dict, part: float, margin: float = 0.0025) -> list[tuple[float, float]]:
    """Two spots side by side along x in a two-part area, each holding one part."""
    (x, y), (hx, _) = zone["xy"], zone_half(zone)
    d = hx - part / 2 - margin
    return [(round(x - d, 4), round(y, 4)), (round(x + d, 4), round(y, 4))]


def ok_slots(table: dict | None = None) -> list[tuple[float, float]]:
    """The two spots in the OK area."""
    table = table or load_table()
    return row_slots(table["ok_zone"], table["block_height"])


def new_part_spots(table: dict | None = None) -> list[tuple[float, float]]:
    """Where new parts are put down for the robot to pick: the only place it picks from, so the
    open jaws have room (see _zones_note in table.json)."""
    table = table or load_table()
    return row_slots(table["new_zone"], table["block_height"], margin=0.0)


TRAY_WALL_MARGIN = 0.008  # keep parts this far inside the tray's walls (drops land within a few mm)


def tray_slots(tray: dict, table: dict | None = None) -> list[tuple[float, float]]:
    """Four spots in a tray given as {"xy": [x, y], "half_size": h} (the simulator's tray)."""
    table = table or load_table()
    return square_slots(tray["xy"], tray["half_size"], table["block_height"], TRAY_WALL_MARGIN)


def in_safe_box(x: float, y: float, table: dict | None = None) -> bool:
    """Inside the work zone: the box, and (if "reach_r" is given) the arm's reach pointing
    straight down, a half-ring around its base from reach_r[0] to reach_r[1]."""
    box = (table or load_table())["safe_box"]
    if not (box["x"][0] <= x <= box["x"][1] and box["y"][0] <= y <= box["y"][1]):
        return False
    if "reach_r" in box:
        r = (x * x + y * y) ** 0.5
        return box["reach_r"][0] <= r <= box["reach_r"][1]
    return True


def clamp_to_zone(x: float, y: float, box: dict) -> tuple[float, float]:
    """The nearest point inside the work zone (for following a hand)."""
    x = min(max(x, box["x"][0]), box["x"][1])
    y = min(max(y, box["y"][0]), box["y"][1])
    if "reach_r" in box:
        r = (x * x + y * y) ** 0.5 or 1e-9
        target = min(max(r, box["reach_r"][0]), box["reach_r"][1])
        x, y = x * target / r, y * target / r
    return x, y


def work_zone_polygon(table: dict | None = None, step: float = 0.001) -> list[tuple[float, float]]:
    """The work zone's outline as table points, for drawing (the box, cut to the reach)."""
    import cv2

    table = table or load_table()
    box = table["safe_box"]
    xs = np.arange(box["x"][0], box["x"][1] + step / 2, step)
    ys = np.arange(box["y"][0], box["y"][1] + step / 2, step)
    mask = np.array([[in_safe_box(x, y, table) for y in ys] for x in xs], dtype=np.uint8)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    biggest = max(contours, key=cv2.contourArea)[:, 0, :]
    return [(float(xs[i]), float(ys[j])) for j, i in biggest]
