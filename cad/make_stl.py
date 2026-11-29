"""Makes the 3D-printed parts as STL files in cad/stl/, from the sizes the code uses.

    uv run --with trimesh --with manifold3d --with scipy python cad/make_stl.py

The part size comes from table.json (block_height), so if testing changes the part size,
change it there and run this again: the robot and the printed parts stay in step.
The tray's size also comes from table.json ("tray"), which the simulator and the mat use too.
Every part prints flat side down, no supports.

Colours, no stickers: print the cubes green (the code finds a part's exact centre by its colour
on the grey mat, and SO-101 arms are often yellow or orange; see docs/HARDWARE.md). The marked
cube has a raised square on top: add a colour change in the slicer at MARK_CHANGE_MM and the
square prints in the new colour (red for rejects, blue for the odd part).
The camera bracket is a spare: a stand with its own ball head doesn't need it.
"""

import json
from pathlib import Path

import numpy as np
import trimesh

HERE = Path(__file__).resolve().parent
OUT = HERE / "stl"
TABLE = json.loads((HERE.parent / "table.json").read_text())

PART = TABLE["block_height"] * 1000   # mm, 40 by default
CHAMFER = 0.5                         # mm, softens the edges so the gripper slides on
MARK_SIDE = TABLE["parts"]["mark_side"] * 1000      # mm, the printed mark on top of a marked cube
MARK_HEIGHT = TABLE["parts"]["mark_height"] * 1000  # mm (the simulator draws the same mark)
MARK_CHANGE_MM = PART                 # slicer colour change at this height: the mark starts here
TRAY_INNER, TRAY_WALL, TRAY_HEIGHT, TRAY_FLOOR = (TABLE["tray"][k] * 1000 for k in ("inner", "wall", "height", "floor"))
BRACKET_WIDTH, BRACKET_LEG, BRACKET_THICK, SCREW_HOLE = 40.0, 40.0, 4.0, 6.5  # mm, for 1/4"-20 screws


def chamfered_cube(size: float, chamfer: float) -> trimesh.Trimesh:
    """A cube with every edge cut at 45 degrees: the hull of three slightly flattened boxes."""
    s, c = size / 2, size / 2 - chamfer
    corners = []
    for a, b, d in ((s, c, c), (c, s, c), (c, c, s)):
        corners += [(x, y, z) for x in (-a, a) for y in (-b, b) for z in (-d, d)]
    mesh = trimesh.convex.convex_hull(np.array(corners))
    mesh.apply_translation((0, 0, s))  # sits on the bed
    return mesh


def marked_cube() -> trimesh.Trimesh:
    """The cube with a raised square on top, printed in another colour by a colour change."""
    mark = trimesh.creation.box((MARK_SIDE, MARK_SIDE, MARK_HEIGHT))
    mark.apply_translation((0, 0, PART + MARK_HEIGHT / 2 - 0.01))  # a hair of overlap so they fuse
    return chamfered_cube(PART, CHAMFER).union(mark)


def tray() -> trimesh.Trimesh:
    outer = TRAY_INNER + 2 * TRAY_WALL
    box = trimesh.creation.box((outer, outer, TRAY_HEIGHT))
    hollow = trimesh.creation.box((TRAY_INNER, TRAY_INNER, TRAY_HEIGHT))
    hollow.apply_translation((0, 0, TRAY_FLOOR))
    mesh = box.difference(hollow)
    mesh.apply_translation((0, 0, TRAY_HEIGHT / 2))
    return mesh


def bracket() -> trimesh.Trimesh:
    """90-degree L: one leg screws under the boom, the other holds the camera pointing down."""
    base = trimesh.creation.box((BRACKET_LEG, BRACKET_WIDTH, BRACKET_THICK))
    base.apply_translation((BRACKET_LEG / 2, 0, BRACKET_THICK / 2))
    upright = trimesh.creation.box((BRACKET_THICK, BRACKET_WIDTH, BRACKET_LEG))
    upright.apply_translation((BRACKET_THICK / 2, 0, BRACKET_LEG / 2))
    mesh = base.union(upright)
    hole_down = trimesh.creation.cylinder(radius=SCREW_HOLE / 2, height=BRACKET_THICK * 3, sections=48)
    hole_down.apply_translation((BRACKET_THICK + (BRACKET_LEG - BRACKET_THICK) / 2, 0, BRACKET_THICK / 2))
    hole_side = trimesh.creation.cylinder(radius=SCREW_HOLE / 2, height=BRACKET_THICK * 3, sections=48)
    hole_side.apply_transform(trimesh.transformations.rotation_matrix(np.pi / 2, (0, 1, 0)))
    hole_side.apply_translation((BRACKET_THICK / 2, 0, BRACKET_THICK + (BRACKET_LEG - BRACKET_THICK) / 2))
    return mesh.difference(hole_down).difference(hole_side)


def main() -> None:
    OUT.mkdir(exist_ok=True)
    parts = {
        f"part_cube_{PART:.0f}mm.stl": chamfered_cube(PART, CHAMFER),
        f"part_cube_marked_{PART:.0f}mm.stl": marked_cube(),
        f"reject_tray_{TRAY_INNER:.0f}mm.stl": tray(),
        "camera_bracket_L.stl": bracket(),
    }
    for name, mesh in parts.items():
        assert mesh.is_watertight, name
        mesh.export(OUT / name)
        x, y, z = mesh.extents
        print(f"{name:32} {x:.0f} x {y:.0f} x {z:.0f} mm")
    print(f"Marked cube: colour change at {MARK_CHANGE_MM:.1f} mm in the slicer.")


if __name__ == "__main__":
    main()
