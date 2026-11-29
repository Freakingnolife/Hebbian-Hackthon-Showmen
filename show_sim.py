"""MuJoCo plant for "Show me once": an SO-101 over a mat with part cubes and a low tray.

Connects to the RUA station's plant socket (its simulator profile, found by rua_sim/profile.py) like sim.py does,
and serves two cameras plus the scene state on http://127.0.0.1:8800:

  /live               both cameras and the scene state, refreshing
  /frame/top.jpg      overhead camera (what Gemini and the pixel-to-table code use)
  /frame/front.jpg    a front view for videos (add ?big for 960x720, on any camera)
  /frame/close.jpg    a close-up of the gripper, for videos
  /state              JSON: blocks, tray, tip, gripper, pick/drop events, jaw clearance
  POST /clearance_reset  start a fresh jaw clearance and footprint measurement
  POST /reset         put everything back where it started
  POST /hand          {"tip": [0.16, 0.11]}: a person's pointing hand, fingertip over that
                      point; {"tip": null} takes it away (for testing teaching with photos
                      and pointing)
  POST /move          {"name": "purple", "x": 0.2, "y": 0.05}: move a block or the tray
                      by hand, like a judge would (in the sorting scene, this also brings
                      a waiting part onto the table)

  --scene blocks      three coloured blocks and the tray (default)
  --scene sorting     the demo job: wooden parts, red-marked rejects go in the tray,
                      good parts on the printed OK square; spares wait off the table

Grasping is simplified on purpose: when the jaws close around a block it sticks to
them, and it drops when they open (into the tray if it is over the tray). The arm,
RUA and the camera pipeline are real; only the contact physics is skipped.
"""

import argparse
import io
import json
import queue
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from rua_sim.assets import choose_gl_backend, robot_urdf

choose_gl_backend()
import mujoco  # noqa: E402
import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

from rua_sim.connection import PlantConnection  # noqa: E402
from rua_sim.contract import SimState  # noqa: E402

MAT_PNG = Path(__file__).resolve().parent / "records" / "sim_mat_texture.png"
TABLE = json.loads((Path(__file__).parent / "table.json").read_text())
ARM_JOINTS = ["shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll"]
JOINTS = ARM_JOINTS + ["gripper"]
START = [0.0, -1.6, 1.3, 1.4, 0.0, 0.0]
FORCE_LIMIT = 3.0  # N·m per joint, efforts reported as % of this

HALF = TABLE["block_height"] / 2  # blocks are cubes
_NZ = TABLE["new_zone"]  # parts start on the new-parts spots (showme.table.new_part_spots)
NEW_SPOTS = [(round(_NZ["xy"][0] + sx * (_NZ["half"][0] - TABLE["block_height"] / 2), 4), _NZ["xy"][1]) for sx in (-1, 1)]
PARTS = TABLE["parts"]  # the real printed parts' colours and mark size (table.json)
PART_RGB = tuple(PARTS["colour_rgb"])
RED_MARK, BLUE_MARK = tuple(PARTS["mark_rgb"]["red"]), tuple(PARTS["mark_rgb"]["blue"])
# name: (colour, mark colour or None, starting (x, y) or None = waiting off the table)
SCENES = {
    "blocks": {  # the first practice: three coloured blocks and the tray
        "purple": ((0.55, 0.25, 0.80), None, (0.15, 0.10)),
        "red": ((0.85, 0.15, 0.15), None, (0.21, 0.04)),
        "green": ((0.20, 0.70, 0.25), None, (0.22, 0.11)),
    },
    "sorting": {  # the demo job: good parts to the OK square, red-marked rejects to the tray
        "good1": (PART_RGB, None, NEW_SPOTS[0]),
        "reject1": (PART_RGB, RED_MARK, NEW_SPOTS[1]),
        "good2": (PART_RGB, None, None),
        "reject2": (PART_RGB, RED_MARK, None),
        "odd": (PART_RGB, BLUE_MARK, None),  # a kind the robot has never seen: it should ask
    },
}
BLOCKS = SCENES["blocks"]  # chosen with --scene in main()
OK_ZONE = TABLE["ok_zone"]
SCENE_NAME, SCENE_MARKS = "blocks", {}
TRAY = TABLE["tray"]  # the printed reject tray (cad/stl), from table.json
TRAY_START, TRAY_HALF, TRAY_WALL = tuple(TRAY["xy"]), TRAY["inner"] / 2, TRAY["height"]  # TRAY_HALF: inside
# Gripper angles (rad). JAW_STOP, where a held part stops the moving jaw, is worked out from
# the SO-101 meshes for the part size in table.json (jaw_touch_angle, when the model is built).
JAW_STOP = 0.4   # replaced at start-up
CLOSE_BELOW, OPEN_ABOVE = JAW_STOP + 0.01, JAW_STOP + 0.05  # closing past this grabs; opening past this lets go


def jaw_touch_angle(m: mujoco.MjModel, part: float, gap: float = 0.003) -> float:
    """The gripper angle at which the moving jaw first touches a part of side `part` held
    `gap` from the fixed jaw face, from the jaw's mesh (the real shape)."""
    d = mujoco.MjData(m)
    gripper, jaw = m.body("gripper_link").id, m.body("moving_jaw_so101_v1_link").id
    angle_adr = m.joint("gripper").qposadr[0]
    meshes = [(g, m.mesh_vert[m.mesh_vertadr[m.geom_dataid[g]]:
                              m.mesh_vertadr[m.geom_dataid[g]] + m.mesh_vertnum[m.geom_dataid[g]]])
              for g in range(m.ngeom) if m.geom_bodyid[g] == jaw and m.geom_type[g] == mujoco.mjtGeom.mjGEOM_MESH]
    for angle in np.arange(1.2, 0.0, -0.002):
        d.qpos[angle_adr] = angle
        mujoco.mj_kinematics(m, d)
        rot = d.xmat[gripper].reshape(3, 3)
        centre = d.site("tip").xpos + (part / 2 + gap - FIXED_JAW) * rot[:, 0]
        for g, verts in meshes:
            local = (d.geom_xpos[g] + verts @ d.geom_xmat[g].reshape(3, 3).T - centre) @ rot
            if np.any(np.all(np.abs(local) < part / 2, axis=1)):
                return float(angle)
    raise RuntimeError("the jaws never touch the part")
GRASP_OFFSET = TABLE["grasp_offset"]  # middle of the jaws, from the fixed jaw face
HAND_AWAY = [3.0, 3.0, -1.0]  # where the simulated hand waits, out of sight
HAND_TIP_Z = 0.05  # the fingertip's height above the table while pointing
GRIPPER = "stock"  # --gripper: or "soft-gripper-camera"
FIXED_JAW = 0.0  # the fixed jaw face's distance from RUA's tool point, for GRIPPER (table.json grippers)
TOP_CAMERA = (*TABLE["camera_xy"], TABLE["camera_height"])
FRONT_CAMERA = (0.62, -0.30, 0.40)
CLOSE_CAMERA = (0.42, 0.06, 0.12)  # close-up of the gripper over the work zone


def parked(i: int) -> tuple[float, float]:
    """Where a part waits until a judge brings it in: off the table, out of both cameras."""
    return (1.5, 0.3 * i)


def look_at(position: tuple, target: tuple) -> list[float]:
    """xyaxes for a camera at `position` looking at `target`, world +z up."""
    forward = np.subtract(target, position) / np.linalg.norm(np.subtract(target, position))
    right = np.cross(forward, [0, 0, 1])
    right /= np.linalg.norm(right)
    return [*right, *np.cross(right, forward)]


ARM_MISPLACED = (0.0, 0.0)  # --arm-misplaced: the arm's base stands this far off its printed outline


def build_model() -> mujoco.MjModel:
    spec = mujoco.MjSpec.from_file(str(robot_urdf(GRIPPER)))
    spec.body("base_link").pos = [*ARM_MISPLACED, 0.0]  # practise calibrate-arm against a known error
    spec.compiler.discardvisual = False
    spec.compiler.fusestatic = False
    spec.option.gravity = [0, 0, 0]  # servos hold pose; blocks are moved by the grasp logic
    spec.option.timestep = 0.002
    spec.visual.global_.offwidth = 960
    spec.visual.global_.offheight = 720
    for name in JOINTS:
        j = spec.joint(name)
        j.armature = 0.01
        j.damping = np.array([0.6, 0.0, 0.0])  # passive damping keeps it stable
        a = spec.add_actuator()
        a.name = f"act_{name}"
        a.target = name
        a.trntype = mujoco.mjtTrn.mjTRN_JOINT
        a.set_to_position(kp=20.0, kv=0.3)  # soft like a real servo: RUA allows ~0.16 rad lag under 80% effort
        a.forcerange = [-FORCE_LIMIT, FORCE_LIMIT]
        a.forcelimited = True
    for g in spec.geoms:
        g.contype = 0
        g.conaffinity = 0
    spec.visual.headlight.diffuse = [0.15, 0.15, 0.15]
    spec.visual.headlight.ambient = [0.2, 0.2, 0.2]
    w = spec.worldbody
    w.add_light(pos=[0.2, 0, 1.2], dir=[0, 0, -1], diffuse=[0.45, 0.45, 0.45])
    w.add_light(pos=[0.6, -0.4, 0.7], dir=[-1, 0.6, -0.9], diffuse=[0.2, 0.2, 0.2])
    box = mujoco.mjtGeom.mjGEOM_BOX
    cyl = mujoco.mjtGeom.mjGEOM_CYLINDER
    w.add_geom(type=box, size=[0.45, 0.45, 0.005], pos=[0.2, 0, -0.006],
               rgba=[0.55, 0.45, 0.35, 1], contype=0, conaffinity=0)  # wooden table
    mat = TABLE["mat"]
    (x0, x1), half_y = mat["paper_x"], mat["paper_mm"][0] / 2000
    # Texture the mat with the exact picture print_mat.py prints, so the simulated mat
    # and the paper one can't drift apart (markers, work zone and base outline).
    from print_mat import render_mat
    MAT_PNG.parent.mkdir(exist_ok=True)
    render_mat(dpi=150).save(MAT_PNG)
    spec.add_texture(name="mat", type=mujoco.mjtTexture.mjTEXTURE_2D, file=str(MAT_PNG))
    tex_mat = spec.add_material(name="mat", specular=0.0, shininess=0.0, texrepeat=[1, 1], texuniform=False)
    tex_mat.textures[mujoco.mjtTextureRole.mjTEXROLE_RGB] = "mat"
    # plane local x = image right = the arm's right (-y); local y = image up = forward (+x)
    w.add_geom(type=mujoco.mjtGeom.mjGEOM_PLANE, size=[half_y, (x1 - x0) / 2, 0.01],
               pos=[(x0 + x1) / 2, 0, 0.0], quat=[0.70710678, 0, 0, -0.70710678],
               material="mat", contype=0, conaffinity=0)  # the printed A3 mat
    for i, (name, (rgb, mark, start)) in enumerate(BLOCKS.items()):
        spec.add_material(name=f"foam_{name}", rgba=[*rgb, 1], specular=0.0, shininess=0.0)
        b = w.add_body(pos=[*(start or parked(i)), HALF], mocap=True)
        b.name = f"block_{name}"
        g = b.add_geom(type=box, size=[HALF, HALF, HALF], material=f"foam_{name}", contype=0, conaffinity=0)
        g.name = f"block_{name}"
        if mark:  # the printed mark: a square raised on the top face, as in cad/stl/part_cube_marked
            side, height = PARTS["mark_side"] / 2, PARTS["mark_height"] / 2
            b.add_geom(type=box, size=[side, side, height], pos=[0, 0, HALF + height],
                       rgba=[*mark, 1], contype=0, conaffinity=0)
    tray = w.add_body(pos=[*TRAY_START, 0], mocap=True)
    tray.name = "tray"
    blue = [*PARTS["tray_rgb"], 1]
    outer = TRAY_HALF + TRAY["wall"]
    tray.add_geom(type=box, size=[outer, outer, TRAY["floor"] / 2], pos=[0, 0, TRAY["floor"] / 2],
                  rgba=blue, contype=0, conaffinity=0)
    for sx, sy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        mid = TRAY_HALF + TRAY["wall"] / 2  # each wall's centre line
        tray.add_geom(type=box, pos=[sx * mid, sy * mid, TRAY_WALL / 2],
                      size=[TRAY["wall"] / 2 if sx else outer, TRAY["wall"] / 2 if sy else outer, TRAY_WALL / 2],
                      rgba=blue, contype=0, conaffinity=0)
    # A person's pointing hand, for testing teaching with photos and pointing (POST /hand): a
    # finger and a forearm reaching in from the far side of the table. Kept out of sight.
    hand = w.add_body(pos=HAND_AWAY, mocap=True)
    hand.name = "hand"
    skin = [0.87, 0.68, 0.55, 1]
    hand.add_geom(type=mujoco.mjtGeom.mjGEOM_CAPSULE, fromto=[0, 0, 0, 0.07, 0, 0.015], size=[0.009, 0, 0],
                  rgba=skin, contype=0, conaffinity=0)
    hand.add_geom(type=mujoco.mjtGeom.mjGEOM_CAPSULE, fromto=[0.07, 0, 0.015, 0.42, 0.04, 0.12], size=[0.035, 0, 0],
                  rgba=skin, contype=0, conaffinity=0)
    tip = spec.body("gripper_frame_link")
    site = tip.add_site(size=[0.003, 0, 0], rgba=[1, 1, 0, 0])
    site.name = "tip"
    top = w.add_camera(pos=list(TOP_CAMERA), fovy=45)
    top.name = "top"
    top.alt.type = mujoco.mjtOrientation.mjORIENTATION_XYAXES
    top.alt.xyaxes = [0, -1, 0, 1, 0, 0]  # image up = arm forward (+x), image right = arm's right
    front = w.add_camera(pos=list(FRONT_CAMERA), fovy=45)
    front.name = "front"
    front.alt.type = mujoco.mjtOrientation.mjORIENTATION_XYAXES
    front.alt.xyaxes = look_at(FRONT_CAMERA, (0.16, 0.0, 0.04))
    close = w.add_camera(pos=list(CLOSE_CAMERA), fovy=40)
    close.name = "close"
    close.alt.type = mujoco.mjtOrientation.mjORIENTATION_XYAXES
    close.alt.xyaxes = look_at(CLOSE_CAMERA, (0.16, 0.01, 0.05))
    return spec.compile()


class Plant:
    def __init__(self) -> None:
        self.m = build_model()
        global JAW_STOP, CLOSE_BELOW, OPEN_ABOVE
        JAW_STOP = jaw_touch_angle(self.m, TABLE["block_height"])
        CLOSE_BELOW, OPEN_ABOVE = JAW_STOP + 0.01, JAW_STOP + 0.05
        print(f"A {TABLE['block_height'] * 1000:.0f} mm part stops the jaws at {JAW_STOP:.3f} rad "
              f"(gripper setting {JAW_STOP / 1.5:.2f})", flush=True)
        self.d = mujoco.MjData(self.m)
        self.qadr = [self.m.joint(n).qposadr[0] for n in JOINTS]
        self.vadr = [self.m.joint(n).dofadr[0] for n in JOINTS]
        self.block_mocap = {n: self.m.body(f"block_{n}").mocapid[0] for n in BLOCKS}
        self.tray_mocap = self.m.body("tray").mocapid[0]
        self.hand_mocap = self.m.body("hand").mocapid[0]
        self.gripper_body = self.m.body("gripper_link").id
        self._setup_clearance()
        self.lock = threading.Lock()
        self.held: str | None = None
        self.held_offset = np.zeros(3)
        self.last_gripper = 0.0
        self.events: list[dict] = []
        for a, q in zip(self.qadr, START, strict=True):
            self.d.qpos[a] = q
        self.d.ctrl[:] = START
        self.reset()
        self.render_q: queue.Queue = queue.Queue()
        threading.Thread(target=self.render_worker, daemon=True).start()

    # -- jaw clearance ----------------------------------------------------
    # The simulated jaws pass through parts (grasping is simplified), but real jaws would hit
    # them. So we measure how close the gripper's real surface (every vertex of its meshes)
    # comes to each part and to the tray walls (all boxes), and report a touch as a "jaw_hit"
    # event: a layout too packed for the real arm then fails in the simulator too.
    CLEARANCE_EVERY = 10       # measure every Nth physics step
    PART_BEING_GRASPED = 0.03  # m: a part this close to the middle of the jaws is the one they're for

    def _setup_clearance(self) -> None:
        gripper = self.m.body("gripper_link").id
        family = {gripper}
        for _ in range(3):
            family |= {b for b in range(self.m.nbody) if self.m.body_parentid[b] in family}
        self.jaw_meshes = []  # (geom id, its vertices in the geom's own frame)
        for g in range(self.m.ngeom):
            if self.m.geom_bodyid[g] in family and self.m.geom_type[g] == mujoco.mjtGeom.mjGEOM_MESH:
                mid = self.m.geom_dataid[g]
                start, n = self.m.mesh_vertadr[mid], self.m.mesh_vertnum[mid]
                self.jaw_meshes.append((g, self.m.mesh_vert[start:start + n].copy()))
        self.part_geoms = {n: self.m.geom(f"block_{n}").id for n in BLOCKS}
        tray = self.m.body("tray").id
        self.tray_geoms = [g for g in range(self.m.ngeom) if self.m.geom_bodyid[g] == tray][1:]  # walls, not floor
        self.min_clearance = 1.0
        self.touching: set[str] = set()
        self._clearance_tick = 0
        self.footprint = np.zeros(4)  # the gripper's reach below part height, from the jaw middle
        self.target_gap = 1.0  # closest the open moving jaw came to the part it was going around
        self.closest = ""      # what the gripper came closest to, and where

    def _gripper_points(self, moving_jaw_only: bool = False) -> np.ndarray:
        jaw = self.m.body("moving_jaw_so101_v1_link").id
        pts = [self.d.geom_xpos[g] + verts @ self.d.geom_xmat[g].reshape(3, 3).T for g, verts in self.jaw_meshes
               if not moving_jaw_only or self.m.geom_bodyid[g] == jaw]
        return np.concatenate(pts)

    def _gap_to_box(self, pts: np.ndarray, g: int) -> float:
        """How far the closest point is outside box geom g (negative: inside it)."""
        local = (pts - self.d.geom_xpos[g]) @ self.d.geom_xmat[g].reshape(3, 3)
        outside = np.abs(local) - self.m.geom_size[g]
        return float(np.max(outside, axis=1).min())

    def _check_clearance(self) -> None:
        self._clearance_tick += 1
        if self._clearance_tick % self.CLEARANCE_EVERY:
            return
        middle = self._jaw_middle()
        obstacles = [("tray wall", g) for g in self.tray_geoms]
        pts = self._gripper_points()
        # jaws held open (not in the middle of closing on the part): what the descent has to clear
        jaws_open = self.d.qpos[self.qadr[5]] > CLOSE_BELOW and abs(self.d.qvel[self.vadr[5]]) < 0.05
        for name, g in self.part_geoms.items():
            p = self.d.mocap_pos[self.block_mocap[name]]
            if name == self.held or abs(p[0]) > 1:
                continue
            if np.linalg.norm(p[:2] - middle[:2]) < self.PART_BEING_GRASPED:
                if jaws_open:  # going down around the part: the open moving jaw must not touch it
                    jaw_pts = self._gripper_points(True)
                    gap = self._gap_to_box(jaw_pts, g)
                    if gap < self.target_gap:
                        local = (jaw_pts - self.d.geom_xpos[g]) @ self.d.geom_xmat[g].reshape(3, 3)
                        i = int(np.argmin(np.max(np.abs(local) - self.m.geom_size[g], axis=1)))
                        self.target_gap, self.target_where = gap, [round(1000 * float(v)) for v in local[i]]
                continue
            obstacles.append((name, g))
        low = pts[pts[:, 2] < 2 * HALF + 0.002][:, :2] - middle[:2]  # what can touch a part on the table
        if len(low):
            self.footprint[:2] = np.minimum(self.footprint[:2], low.min(axis=0))
            self.footprint[2:] = np.maximum(self.footprint[2:], low.max(axis=0))
        now = set()
        for what, g in obstacles:
            gap = self._gap_to_box(pts, g)
            if gap < self.min_clearance:
                self.min_clearance, self.closest = gap, f"{what} near ({middle[0]:.3f}, {middle[1]:.3f}, {middle[2]:.3f})"
            if gap < 0:
                now.add(what)
                if what not in self.touching:
                    self.events.append({"event": "jaw_hit", "what": what, "t": round(float(self.d.time), 2),
                                        "at": [round(float(v), 3) for v in middle[:2]]})
                    print(f"[sim] the gripper would hit {what} at {middle[0]:.3f}, {middle[1]:.3f}", flush=True)
        self.touching = now

    # -- scene ------------------------------------------------------------
    def reset(self) -> None:
        for i, (name, (_, _, start)) in enumerate(BLOCKS.items()):
            self.d.mocap_pos[self.block_mocap[name]] = [*(start or parked(i)), HALF]
        self.d.mocap_pos[self.tray_mocap] = [*TRAY_START, 0]
        self.d.mocap_pos[self.hand_mocap] = HAND_AWAY
        self.held = None
        self.events.clear()
        self.min_clearance, self.touching, self.footprint, self.target_gap = 1.0, set(), np.zeros(4), 1.0
        self.closest = ""
        mujoco.mj_forward(self.m, self.d)

    def hand(self, tip: list[float] | None) -> None:
        """Put the simulated hand's fingertip over (x, y), or take the hand away (None)."""
        self.d.mocap_pos[self.hand_mocap] = HAND_AWAY if tip is None else [float(tip[0]), float(tip[1]), HAND_TIP_Z]
        mujoco.mj_forward(self.m, self.d)

    def move(self, name: str, x: float, y: float) -> None:
        if name == "tray":
            self.d.mocap_pos[self.tray_mocap] = [x, y, 0]
        elif name in BLOCKS:
            if self.held == name:
                self.held = None
            self.d.mocap_pos[self.block_mocap[name]] = [x, y, HALF]
        else:
            raise KeyError(name)
        mujoco.mj_forward(self.m, self.d)

    @staticmethod
    def in_ok(xy) -> bool:
        half = OK_ZONE["half"] if isinstance(OK_ZONE["half"], list) else [OK_ZONE["half"]] * 2
        return bool(np.all(np.abs(np.asarray(xy) - OK_ZONE["xy"]) < np.asarray(half)))

    def tray_xy(self) -> np.ndarray:
        return self.d.mocap_pos[self.tray_mocap][:2].copy()

    def in_tray(self, xy: np.ndarray, margin: float = 0.0) -> bool:
        return bool(np.all(np.abs(xy - self.tray_xy()) < TRAY_HALF - margin))

    def _gripper_rot(self) -> np.ndarray:
        return self.d.xmat[self.gripper_body].reshape(3, 3)

    def _jaw_middle(self) -> np.ndarray:
        """The point between the jaws: the fixed jaw face moved toward the moving jaw. The tool
        point ("tip") is on that face for the stock jaws, FIXED_JAW from it for the soft gripper."""
        closing = self.d.xmat[self.gripper_body].reshape(3, 3)[:, 0]  # gripper link +x
        return self.d.site("tip").xpos + (GRASP_OFFSET - FIXED_JAW) * closing

    def _grasp_logic(self) -> None:
        tip = self._jaw_middle()
        g = float(self.d.qpos[self.qadr[5]])
        if self.held is None and g < CLOSE_BELOW <= self.last_gripper:
            best, best_d = None, 0.012  # the part's centre must be between the jaws
            for name, mid in self.block_mocap.items():
                p = self.d.mocap_pos[mid]
                dist = float(np.hypot(*(tip[:2] - p[:2])))
                if dist < best_d and p[2] - HALF - 0.005 < tip[2] < p[2] + HALF + 0.005:
                    best, best_d = name, dist
            if best:
                self.held = best
                # The moving jaw pushes the part against the fixed jaw: across the jaws, its centre
                # ends half a part from the fixed jaw face (the tool point). Along the jaws it stays.
                mid = self.block_mocap[best]
                closing = self.d.xmat[self.gripper_body].reshape(3, 3)[:, 0]
                closing = np.array([closing[0], closing[1], 0.0]) / (np.hypot(closing[0], closing[1]) or 1.0)
                face = self.d.site("tip").xpos - FIXED_JAW * closing
                across = float(np.dot(self.d.mocap_pos[mid] - face, closing))
                self.d.mocap_pos[mid] = self.d.mocap_pos[mid] - (across - HALF) * closing
                # remembered in the gripper's own frame, so the part turns with the wrist
                self.held_offset = self._gripper_rot().T @ (self.d.mocap_pos[mid] - tip)
                self.events.append({"t": round(self.d.time, 2), "event": "pick", "block": best,
                                    "at": [round(v, 3) for v in tip[:2]]})
        elif self.held is not None and g > OPEN_ABOVE:
            mid = self.block_mocap[self.held]
            xy = self.d.mocap_pos[mid][:2].copy()
            in_tray = self.in_tray(xy, margin=0.006)
            below = sum(1 for n, other in self.block_mocap.items() if n != self.held
                        and np.hypot(*(self.d.mocap_pos[other][:2] - xy)) < 2 * HALF)
            self.d.mocap_pos[mid] = [*xy, (0.003 if in_tray else 0) + HALF + 2 * HALF * below]
            self.events.append({"t": round(self.d.time, 2), "event": "drop", "block": self.held,
                                "at": [round(float(v), 3) for v in xy], "in_tray": in_tray})
            self.held = None
        if self.held is not None:
            self.d.mocap_pos[self.block_mocap[self.held]] = tip + self._gripper_rot() @ self.held_offset
        self.last_gripper = g

    # -- plant ------------------------------------------------------------
    def state(self) -> SimState:
        q = [float(self.d.qpos[a]) for a in self.qadr]
        v = [float(self.d.qvel[a]) for a in self.vadr]
        f = [float(100 * self.d.actuator_force[i] / FORCE_LIMIT) for i in range(5)]
        return SimState(positions=q[:5], velocities=v[:5], efforts=f, gripper_angle=q[5])

    def step(self, targets: list[float], gripper: float | None, seconds: float, powered: bool) -> None:
        with self.lock:
            if powered:
                self.d.ctrl[:5] = targets
                if gripper is not None:
                    self.d.ctrl[5] = gripper
            else:
                self.d.ctrl[:] = [self.d.qpos[a] for a in self.qadr]
            g = self.qadr[5]
            for _ in range(max(1, round(seconds / self.m.opt.timestep))):
                mujoco.mj_step(self.m, self.d)
                if self.held is not None and self.d.qpos[g] < JAW_STOP:
                    # The jaws can't pass through the block: they stop on it, so the
                    # gripper reads "not fully closed", exactly what the grip check uses.
                    self.d.qpos[g] = JAW_STOP
                    self.d.qvel[self.vadr[5]] = 0.0
                self._check_clearance()
            self._grasp_logic()

    def scene(self) -> dict:
        with self.lock:
            blocks = {}
            for name, mid in self.block_mocap.items():
                p = self.d.mocap_pos[mid]
                blocks[name] = {"xy": [round(float(p[0]), 3), round(float(p[1]), 3)],
                                "z": round(float(p[2]), 3), "held": self.held == name,
                                "in_tray": self.in_tray(p[:2]) and self.held != name,
                                "in_ok": self.in_ok(p[:2]) and self.held != name,
                                "mark": SCENE_MARKS.get(name), "on_table": bool(abs(p[0]) < 1)}
            return {"scene": SCENE_NAME, "blocks": blocks, "ok_zone": OK_ZONE,
                    "tray": {"xy": [round(float(v), 3) for v in self.tray_xy()], "half_size": TRAY_HALF},
                    "tip": [round(float(v), 3) for v in self.d.site("tip").xpos],
                    "gripper": round(float(self.d.qpos[self.qadr[5]]), 3),
                    "jaw_min_clearance_mm": round(1000 * self.min_clearance, 1),
                    "jaw_closest": self.closest,
                    "jaw_gap_to_target_mm": round(1000 * self.target_gap, 1),
                    "jaw_gap_to_target_where_mm": getattr(self, "target_where", None),
                    "jaw_footprint_mm": {"x": [round(1000 * self.footprint[0]), round(1000 * self.footprint[2])],
                                         "y": [round(1000 * self.footprint[1]), round(1000 * self.footprint[3])]},
                    "events": list(self.events)}

    # -- rendering --------------------------------------------------------
    def render_worker(self) -> None:
        """All OpenGL work on one thread: the GL context belongs to the thread that made it."""
        renderers = {False: mujoco.Renderer(self.m, 480, 640), True: mujoco.Renderer(self.m, 720, 960)}
        while True:
            camera, big, reply = self.render_q.get()
            with self.lock:
                renderers[big].update_scene(self.d, camera=camera)
            reply.put(renderers[big].render().copy())

    def jpeg(self, camera: str, big: bool = False) -> bytes:
        """A camera's picture: 640x480 as the code uses it, or 960x720 (big) for videos."""
        reply: queue.Queue = queue.Queue()
        self.render_q.put((camera, big, reply))
        buf = io.BytesIO()
        Image.fromarray(reply.get(timeout=10)).save(buf, "JPEG", quality=85)
        return buf.getvalue()


LIVE_PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>SMO · Show me once: sim</title>
<style>body{margin:12px;background:#111;color:#ddd;font:14px -apple-system,system-ui,sans-serif}
.row{display:flex;gap:10px;flex-wrap:wrap}img{width:640px;max-width:48vw;border-radius:6px}
pre{background:#1b1b1b;padding:8px;border-radius:6px;font-size:12px}</style></head><body>
<div class="row"><img id="top"><img id="front"></div><pre id="s">waiting for simulator...</pre>
<script>
async function show(id){const r=await fetch('/frame/'+id+'.jpg?'+Date.now());const u=URL.createObjectURL(await r.blob());
const el=document.getElementById(id);const old=el.src;el.src=u;if(old.startsWith('blob:'))URL.revokeObjectURL(old);}
async function loop(){while(true){try{await show('top');await show('front');
const s=await (await fetch('/state')).json();delete s.events;document.getElementById('s').textContent=JSON.stringify(s,null,1);}
catch(e){await new Promise(r=>setTimeout(r,1000));}}}
loop();
</script></body></html>"""


def serve_http(plant: Plant, port: int) -> None:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args) -> None:
            pass

        def _send(self, body: bytes, ctype: str, status: int = 200) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            path = self.path.split("?")[0]
            if path in ("/", "/live"):
                self._send(LIVE_PAGE.encode(), "text/html; charset=utf-8")
            elif path in ("/frame/top.jpg", "/frame/front.jpg", "/frame/close.jpg", "/frame.jpg"):
                camera = "front" if "front" in path else "close" if "close" in path else "top"
                self._send(plant.jpeg(camera, big="big" in self.path), "image/jpeg")
            elif path == "/state":
                self._send(json.dumps(plant.scene()).encode(), "application/json")
            else:
                self._send(b"not found", "text/plain", 404)

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length) or b"{}") if length else {}
            path = self.path.split("?")[0]
            try:
                with plant.lock:
                    if path == "/reset":
                        plant.reset()
                    elif path == "/clearance_reset":  # start a fresh clearance and footprint measurement
                        plant.min_clearance, plant.touching, plant.footprint = 1.0, set(), np.zeros(4)
                        plant.target_gap, plant.closest = 1.0, ""
                    elif path == "/move":
                        plant.move(body["name"], float(body["x"]), float(body["y"]))
                    elif path == "/hand":
                        plant.hand(body.get("tip"))
                    else:
                        self._send(b"not found", "text/plain", 404)
                        return
            except (KeyError, ValueError) as error:
                self._send(json.dumps({"error": str(error)}).encode(), "application/json", 400)
                return
            self._send(json.dumps(plant.scene()).encode(), "application/json")

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    server.serve_forever()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--work-directory", type=Path, default=Path("/tmp/rua-station"))
    parser.add_argument("--port", type=int, default=8800)
    parser.add_argument("--arm-misplaced", default="0,0", metavar="DX,DY",
                        help="stand the arm's base DX,DY metres off its printed outline, like a real "
                             "setup would be; practise calibrate-arm against it (e.g. 0.008,-0.006)")
    parser.add_argument("--scene", choices=sorted(SCENES), default="blocks",
                        help="blocks: the first practice; sorting: the parts-sorting demo job")
    parser.add_argument("--gripper", choices=sorted(TABLE["grippers"]), default="stock",
                        help="stock jaws, or Hebbian's soft gripper with the wrist camera (start the "
                             "station with its profile: SIM_GRIPPER=soft ./start.sh sorting does both)")
    args = parser.parse_args()
    global BLOCKS, SCENE_NAME, SCENE_MARKS, ARM_MISPLACED, GRIPPER, FIXED_JAW
    GRIPPER, FIXED_JAW = args.gripper, TABLE["grippers"][args.gripper]["fixed_jaw_from_tool"]
    BLOCKS, SCENE_NAME = SCENES[args.scene], args.scene
    ARM_MISPLACED = tuple(float(v) for v in args.arm_misplaced.split(","))
    SCENE_MARKS = {name: ("red" if mark == RED_MARK else "blue" if mark == BLUE_MARK else None)
                   for name, (_, mark, _) in BLOCKS.items()}
    plant = Plant()
    threading.Thread(target=serve_http, args=(plant, args.port), daemon=True).start()
    print(f"live view: http://127.0.0.1:{args.port}/live", flush=True)
    print("simulator built: waiting for the station", flush=True)  # start.sh starts the station on this
    with PlantConnection.connect_sole_arm(args.work_directory) as conn:
        conn.send_hello(JOINTS, plant.state())
        print("plant connected", flush=True)
        while True:
            step = conn.read_step()
            plant.step(step.positions, step.gripper_angle, step.seconds, step.powered)
            conn.send_state(plant.state())


if __name__ == "__main__":
    main()
