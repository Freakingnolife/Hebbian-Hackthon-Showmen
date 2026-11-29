"""Drop test: what happens when the gripper lets go of a part, in real physics.

The main simulator snaps a released part into place (grasping is simplified there). This
test drops a real rigid printed cube (its size from table.json) in MuJoCo, many times, with the small random
knocks a real gripper gives as its jaws open (a sideways push, a spin, a slight tilt), and
measures where it ends up: how far from where it was meant to go, whether it tipped over
(then its colour mark is no longer on top), and whether it hit the part next to it or
ended up outside its area.

    uv run python studies/drop_test.py            # writes studies/drop_test.md

Options compared (sizes and heights from table.json):
  OK area, dropped        released from drop_height, as into the tray
  OK area, placed gently  released from place_height (what the robot does in the OK area)
  OK area, lowest         released 5 mm up (the jaws would swing into the tray wall; for comparison)
  reject tray, dropped    from drop_height, next to 2 parts already in it
"""

import json
import math
import sys
from pathlib import Path

import mujoco
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
TABLE = json.loads((ROOT / "table.json").read_text())
PART = TABLE["block_height"]            # 0.04 m
HALF = PART / 2
DROPS = 300                              # drops per option and per physics setting
SPOT_TOLERANCE = 0.010                   # m: "stayed in its spot" if it ends within 10 mm

# A 40 mm PLA cube printed at 15% infill with 2 walls and solid top and bottom weighs about
# 25 g. PLA on paper: friction about 0.35; PLA on PLA about 0.3. Bounce is uncertain for
# printed parts, so every option is run with a lively and a dead landing.
MASS = 0.025 * (PART / 0.04) ** 2.5   # about 25 g at 40 mm, 12 g at 30 mm (mostly shell)
FRICTION_MAT, FRICTION_PLA = 0.35, 0.30
BOUNCE = {"lively landing": (0.004, 0.25), "dead landing": (0.004, 1.0)}  # solref (time const, damping ratio)

# The knock a real gripper gives as it opens (random, uniform up to these):
PUSH_MAX = 0.06       # m/s sideways (the moving jaw drags the part as it swings away)
SPIN_MAX = 3.0        # rad/s about a random axis
TILT_MAX = math.radians(6)

HIGH = TABLE["drop_height"] - TABLE["grasp_height"]      # part bottom when dropped from drop_height
GENTLE = TABLE["place_height"] - TABLE["grasp_height"]   # part bottom when placed gently in the OK area
OPTIONS = {
    "OK area, dropped": {"drop": HIGH, "lip": 0.0, "neighbours": "ok"},
    "OK area, placed gently": {"drop": GENTLE, "lip": 0.0, "neighbours": "ok"},
    "OK area, lowest": {"drop": 0.005, "lip": 0.0, "neighbours": "ok"},
    "reject tray, dropped": {"drop": HIGH, "lip": TABLE["tray"]["height"], "neighbours": "tray"},
}


def build(option: dict, bounce: tuple[float, float]) -> mujoco.MjModel:
    """The table, the area's walls (if any), the neighbouring parts, and the falling part."""
    timeconst, damping = bounce
    if option["neighbours"] == "ok":   # OK area: its 2 spots side by side, as in table.json
        hx, hy = TABLE["ok_zone"]["half"]
        inner = (2 * hx, 2 * hy)
        d = hx - HALF - 0.0025
        target, others = (-d, 0.0), [(d, 0.0)]
    else:                              # reject tray: as in table.json, 2 parts already in it
        inner = (TABLE["tray"]["inner"],) * 2
        d = TABLE["tray"]["inner"] / 2 - HALF - 0.008
        target, others = (d, d), [(-d, -d), (-d, d)]
    lip, wall = option["lip"], 0.002
    walls = ""
    if lip > 0:
        hx, hy = inner[0] / 2 + wall / 2, inner[1] / 2 + wall / 2
        for x, y, sx, sy in ((hx, 0, wall / 2, inner[1] / 2 + wall), (-hx, 0, wall / 2, inner[1] / 2 + wall),
                             (0, hy, inner[0] / 2 + wall, wall / 2), (0, -hy, inner[0] / 2 + wall, wall / 2)):
            walls += (f'<geom type="box" pos="{x} {y} {lip / 2}" size="{sx} {sy} {lip / 2}" '
                      f'friction="{FRICTION_PLA} 0.005 0.0001"/>')
    neighbours = "".join(
        f'<body pos="{x} {y} {HALF + 0.0001}"><freejoint/><geom type="box" size="{HALF} {HALF} {HALF}" '
        f'mass="{MASS}" friction="{FRICTION_PLA} 0.005 0.0001"/></body>' for x, y in others)
    xml = f"""<mujoco>
  <option timestep="0.0005" integrator="implicitfast" cone="elliptic"/>
  <default><geom solref="{timeconst} {damping}" solimp="0.95 0.99 0.001" condim="4"/></default>
  <worldbody>
    <geom name="mat" type="plane" size="0.3 0.3 0.01" friction="{FRICTION_MAT} 0.005 0.0001"/>
    {walls}
    {neighbours}
    <body name="part" pos="{target[0]} {target[1]} {HALF + option['drop']}">
      <freejoint/>
      <geom type="box" size="{HALF} {HALF} {HALF}" mass="{MASS}" friction="{FRICTION_PLA} 0.005 0.0001"/>
    </body>
  </worldbody>
</mujoco>"""
    model = mujoco.MjModel.from_xml_string(xml)
    model.opt.gravity[:] = (0, 0, -9.81)
    return model, np.array(target), [np.array(o) for o in others], inner, lip


def one_drop(model, target, others, inner, lip, rng) -> dict:
    data = mujoco.MjData(model)
    part = model.body("part").id
    qadr = model.jnt_qposadr[model.body_jntadr[part]]
    vadr = model.jnt_dofadr[model.body_jntadr[part]]
    # a slight random tilt, push and spin, as the jaws open
    axis = rng.normal(size=3)
    axis /= np.linalg.norm(axis)
    tilt = rng.uniform(0, TILT_MAX)
    quat = np.zeros(4)
    mujoco.mju_axisAngle2Quat(quat, axis, tilt)
    data.qpos[qadr + 3:qadr + 7] = quat
    angle = rng.uniform(0, 2 * math.pi)
    push = rng.uniform(0, PUSH_MAX)
    spin_axis = rng.normal(size=3)
    spin_axis /= np.linalg.norm(spin_axis)
    data.qvel[vadr:vadr + 3] = (push * math.cos(angle), push * math.sin(angle), 0)
    data.qvel[vadr + 3:vadr + 6] = spin_axis * rng.uniform(0, SPIN_MAX)
    for _ in range(int(1.5 / model.opt.timestep)):  # 1.5 s: long enough to settle
        mujoco.mj_step(model, data)
    pos = data.xpos[part].copy()
    up = data.xmat[part].reshape(3, 3)[:, 2]          # the part's own "top" direction
    offset = float(np.linalg.norm(pos[:2] - target))
    hit = any(np.linalg.norm(pos[:2] - o) < PART - 0.001 for o in others)
    hx, hy = inner[0] / 2, inner[1] / 2
    outside = bool(abs(pos[0]) > hx or abs(pos[1]) > hy) if lip == 0 else bool(abs(pos[0]) > hx + 0.002 or abs(pos[1]) > hy + 0.002)
    return {"offset_mm": 1000 * offset, "tipped": bool(up[2] < 0.9), "hit_neighbour": hit,
            "on_top": bool(pos[2] > PART * 1.2), "outside": outside}


def main() -> None:
    rng = np.random.default_rng(7)
    rows = []
    for name, option in OPTIONS.items():
        for bounce_name, bounce in BOUNCE.items():
            model, target, others, inner, lip = build(option, bounce)
            results = [one_drop(model, target, others, inner, lip, rng) for _ in range(DROPS)]
            offsets = np.array([r["offset_mm"] for r in results])
            good = [r["offset_mm"] <= 1000 * SPOT_TOLERANCE and not r["tipped"] and not r["on_top"]
                    and not r["outside"] for r in results]
            rows.append({
                "option": name, "landing": bounce_name,
                "good_pct": 100 * float(np.mean(good)),
                "median_mm": float(np.median(offsets)), "worst_mm": float(offsets.max()),
                "tipped_pct": 100 * float(np.mean([r["tipped"] for r in results])),
                "on_top_pct": 100 * float(np.mean([r["on_top"] for r in results])),
                "outside_pct": 100 * float(np.mean([r["outside"] for r in results])),
            })
            r = rows[-1]
            print(f"{name:12} {bounce_name:15} good {r['good_pct']:5.1f}%  median {r['median_mm']:5.1f} mm  "
                  f"worst {r['worst_mm']:5.1f} mm  tipped {r['tipped_pct']:4.1f}%  on another part "
                  f"{r['on_top_pct']:4.1f}%  left its area {r['outside_pct']:4.1f}%", flush=True)
    intro = (f"{DROPS} drops per row of a {PART * 1000:.0f} mm, {MASS * 1000:.0f} g printed cube, each with a random sideways push "
             f"(up to {PUSH_MAX * 100:.0f} cm/s), spin (up to {SPIN_MAX:.0f} rad/s) and tilt (up to "
             f"{math.degrees(TILT_MAX):.0f}°) as the jaws open. \"Good\" = ended within "
             f"{SPOT_TOLERANCE * 1000:.0f} mm of its spot, upright (mark on top), not on another part, inside its area.")
    lines = ["# Drop test", "", intro,
             "", "| Option | Landing | Good | Median offset | Worst | Tipped | On another part | Left its area |",
             "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for r in rows:
        lines.append(f"| {r['option']} | {r['landing']} | {r['good_pct']:.0f}% | {r['median_mm']:.1f} mm | "
                     f"{r['worst_mm']:.1f} mm | {r['tipped_pct']:.0f}% | {r['on_top_pct']:.0f}% | {r['outside_pct']:.0f}% |")
    (Path(__file__).with_suffix(".md")).write_text("\n".join(lines) + "\n")
    print(f"Saved {Path(__file__).with_suffix('.md')}")


if __name__ == "__main__":
    sys.exit(main())
