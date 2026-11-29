"""calibrate-arm: the arm measures where its base really stands, using the overhead camera.

The arm's base never sits exactly on its printed outline. Even a few millimetres off makes
grabs miss on the real arm. This routine finds the error by itself:

  1. photo of the empty work zone
  2. a person puts one part on the OK area (the simulator does it by itself)
  3. the arm picks the part where the camera sees it and puts it down on a known spot
  4. the camera measures where the part really landed; the difference is the arm's offset
  5. repeat with the correction until it lands within about 3 mm, then show the result

On the real arm the new offset is saved to table.json only after you confirm (--yes skips
the question, for the simulator). Only the arm offset is ever changed, within 3 cm.
"""

from __future__ import annotations

import io
import json
import urllib.request

import cv2
import numpy as np
from PIL import Image, ImageDraw

from showme.camera import OverheadCamera
from showme.skills import Robot, SkillError
from showme.table import TABLE_FILE, TableMap, load_table

TARGET = (0.18, 0.0)        # where the arm puts the part down: the middle of the work zone
GOOD_ENOUGH_M = 0.003       # stop once a part lands this close to the target
MAX_ROUNDS = 4
MAX_OFFSET_M = 0.03         # never accept a correction bigger than this: something else is wrong


def find_part(empty: np.ndarray, now: np.ndarray, tm: TableMap, table: dict,
              near: tuple[float, float] | None = None, window_m: float = 0.08) -> tuple[float, float]:
    """Table position of a part: the biggest patch that differs from the empty-mat photo,
    near `near` if given. Uses the centre of the patch, read at half the part's height."""
    a, b = now.astype(int), empty.astype(int)
    chroma_a, chroma_b = a.max(axis=2) - a.min(axis=2), b.max(axis=2) - b.min(axis=2)
    # A part changes the colour (or makes it brighter); its shadow only makes the mat darker and
    # stays grey. Counting the shadow would pull the centre several millimetres toward it.
    diff = (np.abs(chroma_a - chroma_b) > 25) | (a.sum(axis=2) - b.sum(axis=2) > 60)
    if near is not None:
        mask = np.zeros_like(diff)
        u, v = tm.table_to_pixel(*near)
        r = window_m / 0.0012  # ~1 px per mm at the overhead camera; generous window
        mask[max(0, int(v - r)):int(v + r), max(0, int(u - r)):int(u + r)] = True
        diff &= mask
    diff = cv2.morphologyEx(diff.astype(np.uint8), cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    count, labels, stats, centres = cv2.connectedComponentsWithStats(diff)
    if count < 2:
        raise SkillError("can't see the part: is it on the mat, inside the camera view?")
    biggest = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    u, v = centres[biggest]
    return tm.pixel_to_table(float(u), float(v), table["block_height"] / 2)


async def _reachable_twist(robot: Robot, candidates) -> float:
    """The first jaw twist (degrees) that reaches the target pointing down."""
    for yaw in candidates:
        try:
            await robot.down_orientation(*TARGET, yaw)
            return yaw
        except SkillError:
            continue
    raise SystemExit(f"No jaw twist from {candidates} reaches the target {TARGET}.")


def _sim(path: str, body: dict | None = None) -> dict:
    request = urllib.request.Request(f"http://127.0.0.1:8800{path}", method="POST" if body is not None else "GET",
                                     data=json.dumps(body).encode() if body is not None else None)
    return json.load(urllib.request.urlopen(request, timeout=10))


async def calibrate_arm(camera_name: str = "sim", assume_yes: bool = False) -> None:
    table = load_table()
    sim = camera_name == "sim"
    async with Robot.connect("calibrate arm") as robot:
        robot.table = dict(robot.table)  # work on a copy: table.json changes only when confirmed
        camera = OverheadCamera.from_name(camera_name, robot.station)
        await robot.park()
        if sim:  # clear the mat; the part goes on later
            for name in _sim("/state")["blocks"]:
                _sim("/move", {"name": name, "x": 1.5, "y": 0.3 * list(_sim("/state")["blocks"]).index(name)})
        else:
            input("Clear the work zone (no parts on the mat), then press Enter...")
        empty = await camera.rgb()
        tm = TableMap.from_image(empty, table)
        if sim:
            first = next(iter(_sim("/state")["blocks"]))
            ok = table["ok_zone"]["xy"]
            _sim("/move", {"name": first, "x": ok[0] + 0.004, "y": ok[1] - 0.003})  # a hand is never exact
        else:
            input("Put ONE part on the OK area, then press Enter...")
        # Look only around the OK area: a phone screen or a hand elsewhere in view also changes the picture
        part = find_part(empty, await camera.rgb(), tm, table, near=tuple(table["ok_zone"]["xy"]))
        print(f"Part seen at ({part[0]:.3f}, {part[1]:.3f})")
        offset = np.array(robot.table.get("arm_offset", [0.0, 0.0]), float)
        # The moving jaw pushes a part against the fixed jaw, so ACROSS the jaws a part always
        # lands in the same place relative to the arm: that one direction shows the arm's error.
        # Turning the jaws 90 degrees between rounds measures the other direction.
        twists = [await _reachable_twist(robot, (90, -90, 45)), await _reachable_twist(robot, (0, 180, 135, -45))]
        settled = 0
        for n in range(1, MAX_ROUNDS * 2 + 1):
            yaw = twists[(n - 1) % 2]
            await robot.pick_at(*part)
            await robot.drop_at(*TARGET, yaw=yaw)
            axis = np.array(await robot.jaw_axis(*TARGET, yaw=yaw))
            await robot.park()
            frame = await camera.rgb()
            part = find_part(empty, frame, tm, table, near=TARGET)
            error = np.subtract(part, TARGET)
            across = float(np.dot(error, axis))
            print(f"round {n} (jaws at {yaw} deg): landed {np.hypot(*error) * 1000:.1f} mm from the target, "
                  f"{across * 1000:+.1f} mm across the jaws")
            settled = settled + 1 if abs(across) < GOOD_ENOUGH_M else 0
            if settled >= 2:  # both directions are within 3 mm
                break
            offset = offset + across * axis
            if np.hypot(*offset) > MAX_OFFSET_M:
                raise SystemExit(f"The correction would be {np.hypot(*offset) * 1000:.0f} mm: too big to be the base "
                                 "position. Check the base sits on its outline and the camera sees all 4 markers.")
            robot.table["arm_offset"] = [round(float(v), 4) for v in offset]
            robot._yaw_cache.clear()
        await robot.park()
    _save_picture(frame, tm, TARGET, part)
    old = table.get("arm_offset", [0.0, 0.0])
    new = [round(float(v), 4) for v in offset]
    print(f"\nArm offset: was ({old[0] * 1000:.1f}, {old[1] * 1000:.1f}) mm, measured "
          f"({new[0] * 1000:.1f}, {new[1] * 1000:.1f}) mm. Last landing {np.hypot(*error) * 1000:.1f} mm off.")
    print("Picture: records/calibrate_arm.jpg (green cross = target, red = where the part landed)")
    if assume_yes or input("Save the new arm offset to table.json? [y/N] ").strip().lower() == "y":
        data = json.loads(TABLE_FILE.read_text())
        data["arm_offset"] = new
        TABLE_FILE.write_text(json.dumps(data, indent=2) + "\n")
        print("Saved.")
    else:
        print("Not saved; table.json is unchanged.")


def _save_picture(rgb: np.ndarray, tm: TableMap, target, landed) -> None:
    img = Image.fromarray(rgb)
    d = ImageDraw.Draw(img)
    for (x, y), colour in ((target, (0, 200, 0)), (landed, (230, 0, 0))):
        u, v = tm.table_to_pixel(x, y)
        d.line([(u - 10, v), (u + 10, v)], fill=colour, width=3)
        d.line([(u, v - 10), (u, v + 10)], fill=colour, width=3)
    records = TABLE_FILE.parent / "records"
    records.mkdir(exist_ok=True)
    img.save(records / "calibrate_arm.jpg")
