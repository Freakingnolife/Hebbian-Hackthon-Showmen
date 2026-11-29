"""grip-check: set grip_empty_below for the real arm, so missed grabs are noticed.

After the gripper closes, pick_at reads how far it closed (0 = fully closed, 1 = fully open).
Closed on nothing, it shuts all the way; closed on a part, the part stops it part-way. The
threshold between the two depends on the arm, so this measures both:

  1. the gripper closes in the air: the "empty" reading
  2. a person puts one part on the OK area (the simulator does it by itself); the camera
     finds it, the arm closes on it: the "holding" reading
  3. grip_empty_below = halfway between the two, saved to table.json after you confirm

Run it before calibrate-arm: calibrate-arm's picks use this check.
"""

from __future__ import annotations

import json

from showme.calibrate_arm import _sim, find_part
from showme.camera import OverheadCamera
from showme.skills import CLOSED, Robot
from showme.table import TABLE_FILE, TableMap, load_table

MIN_GAP = 0.05  # empty and holding closer than this can't be told apart reliably


async def _opening(robot: Robot) -> float | None:
    return (await robot.arm.state()).gripper_opening


async def grip_check(camera_name: str = "sim", assume_yes: bool = False) -> None:
    table = load_table()
    sim = camera_name == "sim"
    async with Robot.connect("grip check") as robot:
        camera = OverheadCamera.from_name(camera_name, robot.station)
        await robot.park()

        await robot.set_gripper(table["grasp_opening"])
        await robot.move.set_gripper(CLOSED)
        empty = await _opening(robot)
        if empty is None:
            raise SystemExit("This arm doesn't report how far the gripper closed, so missed grabs can't be "
                             "noticed automatically. Watch the arm instead; tell Claude.")
        print(f"Closed on nothing: opening {empty:.3f}")

        if sim:
            names = list(_sim("/state")["blocks"])
            for i, name in enumerate(names):
                _sim("/move", {"name": name, "x": 1.5, "y": 0.3 * i})
        else:
            input("Clear the work zone (no parts on the mat), then press Enter...")
        clear = await camera.rgb()
        tm = TableMap.from_image(clear, table)
        ok = table["ok_zone"]["xy"]
        if sim:
            _sim("/move", {"name": names[0], "x": ok[0] + 0.003, "y": ok[1] - 0.002})  # a hand is never exact
        else:
            input("Put ONE part in the middle of the OK area, then press Enter...")
        x, y = find_part(clear, await camera.rgb(), tm, table, near=tuple(ok))
        print(f"Part seen at ({x:.3f}, {y:.3f}); closing on it")

        tool = await robot.grasp_pose(x, y)
        await robot.set_gripper(table["grasp_opening"])
        await robot._tool_to(tool, table["hover_height"], 1.5, "hover")
        await robot._tool_to(tool, table["grasp_height"], 0.8, "lower")
        await robot.move.set_gripper(CLOSED)
        holding = await _opening(robot)
        await robot.set_gripper(table["grasp_opening"])
        await robot._tool_to(tool, table["hover_height"], 1.5, "lift")
        await robot.park()
    if holding is None:
        raise SystemExit("The arm stopped reporting the gripper opening.")
    print(f"Closed on the part: opening {holding:.3f}")

    if holding - empty < MIN_GAP:
        raise SystemExit(f"Empty ({empty:.3f}) and holding ({holding:.3f}) are too close to tell apart. Did the "
                         "jaws close around the part? Check the part was on the OK area, then run it again.")
    threshold = round((empty + holding) / 2, 3)
    print(f"\ngrip_empty_below: was {table['grip_empty_below']}, suggested {threshold} (halfway).")
    if assume_yes or input("Save it to table.json? [y/N] ").strip().lower() == "y":
        data = json.loads(TABLE_FILE.read_text())
        data["grip_empty_below"] = threshold
        TABLE_FILE.write_text(json.dumps(data, indent=2) + "\n")
        print("Saved.")
    else:
        print("Not saved; table.json is unchanged.")
