"""Checks that the arm can work at every point of the work zone (simulator, about 2 minutes).

    ./start.sh sorting                      # in one terminal, wait for READY
    uv run python studies/reach_check.py

The work zone (safe_box in table.json, printed grey on the mat) promises that a part can be
picked up and put down anywhere inside it. This asks RUA's planner, every centimetre across
the zone, for the pose that picks a part there and the pose that puts one down there, and
lists any point where there is none. Run it after changing safe_box or the part size.
Nothing moves: it only asks for previews.
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from showme.skills import Robot, SkillError
from showme.table import in_safe_box, load_table

STEP = 0.01  # m


async def main() -> int:
    table = load_table()
    box = table["safe_box"]
    nx = round((box["x"][1] - box["x"][0]) / STEP) + 1
    ny = round((box["y"][1] - box["y"][0]) / STEP) + 1
    points = [(round(box["x"][0] + i * STEP, 3), round(box["y"][0] + j * STEP, 3))
              for i in range(nx) for j in range(ny)]
    points = [p for p in points if in_safe_box(*p, table)]
    failed = []
    async with Robot.connect("reach check") as robot:
        for x, y in points:
            for what, offset in (("pick", None), ("put down", table["block_height"] / 2)):
                try:
                    await robot.grasp_pose(x, y, offset=offset)
                except SkillError as error:
                    failed.append(f"  {what} at ({x:.3f}, {y:.3f}): {error}")
    print(f"{len(points)} points across the work zone, each checked for a pick and a put-down.")
    if failed:
        print(f"{len(failed)} failed:", *failed, sep="\n")
        return 1
    print("All reachable.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
