"""MuJoCo plant for RUA: an SO-101 in front of a simulated legacy pump control panel.

Connects to the RUA station's plant socket (its simulator profile, found by rua_sim/profile.py), advances physics
for each step, detects button presses from the tool tip, runs the panel's logic, and
serves camera snapshots + panel state over HTTP on :8800 for the agent and for video.
"""

import argparse
import io

from rua_sim.assets import choose_gl_backend, robot_urdf

choose_gl_backend()  # Apple's OpenGL on a Mac, EGL on Linux/WSL
import json
import queue
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import mujoco
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from rua_sim.connection import PlantConnection
from rua_sim.contract import SimState

ARM_JOINTS = ["shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll"]
JOINTS = ARM_JOINTS + ["gripper"]
START = [0.0, -1.6, 1.3, 1.4, 0.0, 0.0]
FORCE_LIMIT = 3.0  # N·m per joint, efforts reported as % of this

# Panel layout (world frame, metres). +X forward from the robot, +Y left.
PANEL_X, PANEL_TOP = 0.25, 0.030
BUTTONS = {
    "SELECT": (PANEL_X, 0.075, (0.2, 0.4, 0.9)),
    "DOWN": (PANEL_X, 0.025, (0.85, 0.85, 0.85)),
    "UP": (PANEL_X, -0.025, (0.85, 0.85, 0.85)),
    "ENTER": (PANEL_X, -0.075, (0.2, 0.75, 0.3)),
    "RESET": (PANEL_X - 0.055, 0.075, (0.9, 0.15, 0.15)),
}
BUTTON_RADIUS, BUTTON_HEIGHT = 0.016, 0.008
PRESS_DEPTH = 0.004  # tip must go this far below the button top to register
DISPLAY_X0, DISPLAY_X1 = PANEL_X + 0.045, PANEL_X + 0.095  # flat screen on the panel top


class PumpPanel:
    """Logic of a two-pump controller with a 2-line display.

    SELECT toggles pump 1/2. UP/DOWN edit the pending setpoint by 5 %.
    ENTER commits the setpoint; pressure follows the committed speed.
    If pump 2 runs above 70 % for a while the E07 overpressure alarm trips;
    RESET clears it only when the committed speed is 30 % or below.
    """

    def __init__(self) -> None:
        self.selected = 1
        self.committed = {1: 25, 2: 20}
        self.pending = dict(self.committed)
        self.alarm: str | None = None
        self.over_since: float | None = None
        self.events: list[dict] = []
        self.sim_time = 0.0
        self.force_alarm = False

    def pressure_bar(self, pump: int) -> float:
        return round(0.4 + 0.055 * self.committed[pump], 1)

    def press(self, name: str) -> None:
        msg = ""
        if self.alarm and name not in ("RESET", "SELECT", "UP", "DOWN", "ENTER"):
            return
        if name == "SELECT":
            self.selected = 2 if self.selected == 1 else 1
            self.pending[self.selected] = self.committed[self.selected]
        elif name == "UP":
            self.pending[self.selected] = min(100, self.pending[self.selected] + 5)
        elif name == "DOWN":
            self.pending[self.selected] = max(0, self.pending[self.selected] - 5)
        elif name == "ENTER":
            self.committed[self.selected] = self.pending[self.selected]
        elif name == "RESET":
            if self.alarm and self.committed[2] <= 30:
                self.alarm = None
                self.force_alarm = False
                self.over_since = None
                msg = "alarm cleared"
            elif self.alarm:
                msg = "reset refused: pump 2 above 30%"
        self.events.append({"t": round(self.sim_time, 2), "button": name, "note": msg,
                            "state": self.snapshot()})

    def tick(self, now: float) -> None:
        self.sim_time = now
        if self.force_alarm and not self.alarm:
            self.alarm = "E07"
        if self.committed[2] > 70:
            self.over_since = self.over_since if self.over_since is not None else now
            if now - self.over_since > 3.0:
                self.alarm = "E07"
        else:
            self.over_since = None

    def lines(self) -> tuple[str, str]:
        p = self.selected
        editing = self.pending[p] != self.committed[p]
        if self.alarm:
            top = f"ALM {self.alarm} P{p} SP{self.pending[p]:3d}%" + ("*" if editing else " ")
        else:
            top = f"PUMP {p}  SP {self.pending[p]:3d}%" + ("*" if editing else " ")
        bottom = f"RUN {self.committed[p]:3d}%  {self.pressure_bar(p):4.1f}bar"
        return top, bottom

    def snapshot(self) -> dict:
        return {"selected": self.selected, "committed": dict(self.committed),
                "pending": dict(self.pending), "alarm": self.alarm,
                "display": list(self.lines()),
                "pressure_bar": {k: self.pressure_bar(k) for k in (1, 2)}}


def build_model() -> mujoco.MjModel:
    spec = mujoco.MjSpec.from_file(str(robot_urdf()))
    spec.compiler.discardvisual = False
    spec.compiler.fusestatic = False
    spec.option.gravity = [0, 0, 0]  # servos hold pose; gravity load is not what we test
    spec.option.timestep = 0.002
    spec.visual.global_.offwidth = 1280
    spec.visual.global_.offheight = 960
    for name in JOINTS:
        j = spec.joint(name)
        j.armature = 0.01
        j.damping = np.array([0.5, 0.0, 0.0])
        a = spec.add_actuator()
        a.name = f"act_{name}"
        a.target = name
        a.trntype = mujoco.mjtTrn.mjTRN_JOINT
        a.set_to_position(kp=60.0, kv=1.5)
        a.forcerange = [-FORCE_LIMIT, FORCE_LIMIT]
        a.forcelimited = True
    for g in spec.geoms:  # kinematic scene: no contacts, the panel logic does the "press"
        g.contype = 0
        g.conaffinity = 0
    w = spec.worldbody
    w.add_light(pos=[0.1, 0, 1.2], dir=[0, 0, -1], diffuse=[0.8, 0.8, 0.8])
    w.add_light(pos=[0.6, 0.4, 0.6], dir=[-1, -0.5, -0.8], diffuse=[0.4, 0.4, 0.4])
    w.add_geom(type=mujoco.mjtGeom.mjGEOM_BOX, size=[0.45, 0.4, 0.005], pos=[0.2, 0, -0.005],
               rgba=[0.55, 0.45, 0.35, 1], contype=0, conaffinity=0)
    w.add_geom(type=mujoco.mjtGeom.mjGEOM_BOX, size=[0.09, 0.12, PANEL_TOP / 2],
               pos=[PANEL_X + 0.015, 0, PANEL_TOP / 2], rgba=[0.25, 0.27, 0.3, 1], contype=0, conaffinity=0)
    for name, (x, y, rgb) in BUTTONS.items():
        b = w.add_body(pos=[x, y, PANEL_TOP])
        b.name = f"btn_{name}"
        g = b.add_geom(type=mujoco.mjtGeom.mjGEOM_CYLINDER,
                   size=[BUTTON_RADIUS, BUTTON_HEIGHT / 2, 0], pos=[0, 0, BUTTON_HEIGHT / 2],
                   rgba=[*rgb, 1], contype=0, conaffinity=0)
        g.name = f"btn_{name}"
    led = w.add_body(pos=[PANEL_X + 0.07, -0.108, PANEL_TOP])
    lg = led.add_geom(type=mujoco.mjtGeom.mjGEOM_SPHERE, size=[0.008, 0, 0],
                 rgba=[0.3, 0.05, 0.05, 1], contype=0, conaffinity=0)
    lg.name = "alarm_led"
    tip = spec.body("gripper_frame_link")
    site = tip.add_site(size=[0.003, 0, 0], rgba=[1, 1, 0, 1])
    site.name = "tip"
    cam = w.add_camera(pos=[0.62, 0.0, 0.42], mode=mujoco.mjtCamLight.mjCAMLIGHT_TARGETBODY)
    cam.name = "table"
    cam.targetbody = "btn_UP"
    cam.fovy = 45
    return spec.compile()


class Plant:
    def __init__(self) -> None:
        self.m = build_model()
        self.d = mujoco.MjData(self.m)
        self.qadr = [self.m.joint(n).qposadr[0] for n in JOINTS]
        self.vadr = [self.m.joint(n).dofadr[0] for n in JOINTS]
        for a, q in zip(self.qadr, START):
            self.d.qpos[a] = q
        self.d.ctrl[:] = START
        mujoco.mj_forward(self.m, self.d)
        self.panel = PumpPanel()
        self.down = {n: False for n in BUTTONS}
        self.lock = threading.Lock()
        self.renderer = None
        self.render_q: queue.Queue = queue.Queue()
        threading.Thread(target=self.render_worker, daemon=True).start()
        self.cam_id = self.m.camera("table").id
        self.led_geom = self.m.geom("alarm_led").id
        self.btn_geoms = {n: self.m.geom(f"btn_{n}").id for n in BUTTONS}
        self.base_rgba = {n: self.m.geom_rgba[g].copy() for n, g in self.btn_geoms.items()}
        self.record_dir: Path | None = None
        self.frame_no = 0
        self.caption = ""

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
            n = max(1, round(seconds / self.m.opt.timestep))
            for _ in range(n):
                mujoco.mj_step(self.m, self.d)
            self._detect_presses()
            self.panel.tick(self.d.time)
            self._update_visuals()

    def _detect_presses(self) -> None:
        tip = self.d.site("tip").xpos
        for name, (x, y, _) in BUTTONS.items():
            top = PANEL_TOP + BUTTON_HEIGHT
            inside = np.hypot(tip[0] - x, tip[1] - y) < BUTTON_RADIUS
            pressed = inside and tip[2] < top - PRESS_DEPTH
            released = (not inside) or tip[2] > top + 0.004
            if pressed and not self.down[name]:
                self.down[name] = True
                self.panel.press(name)
            elif released:
                self.down[name] = False

    def _update_visuals(self) -> None:
        self.m.geom_rgba[self.led_geom] = [1, 0.1, 0.1, 1] if self.panel.alarm else [0.3, 0.05, 0.05, 1]
        for n, g in self.btn_geoms.items():
            rgba = self.base_rgba[n].copy()
            if self.down[n]:
                rgba[:3] *= 0.5
            self.m.geom_rgba[g] = rgba

    def _project(self, point: np.ndarray, width: int, height: int) -> tuple[float, float]:
        cam_pos = self.d.cam_xpos[self.cam_id]
        cam_mat = self.d.cam_xmat[self.cam_id].reshape(3, 3)
        rel = cam_mat.T @ (point - cam_pos)
        f = 0.5 * height / np.tan(np.radians(self.m.cam_fovy[self.cam_id]) / 2)
        return width / 2 + f * rel[0] / -rel[2], height / 2 - f * rel[1] / -rel[2]

    def record_loop(self) -> None:
        """While recording, save a captioned 960x720 frame every 0.1 s of wall time."""
        while True:
            time.sleep(0.1)
            if self.record_dir is None:
                continue
            img = Image.open(io.BytesIO(self.snapshot_png(960, 720)))
            if self.caption:
                draw = ImageDraw.Draw(img)
                draw.rectangle([0, 650, 960, 720], fill=(0, 0, 0))
                try:
                    f = ImageFont.truetype("DejaVuSans.ttf", 22)
                except OSError:
                    f = ImageFont.load_default()
                for i, line in enumerate(self.caption.split("\n")[:2]):
                    draw.text((16, 656 + 30 * i), line, fill=(255, 255, 255), font=f)
            img.convert("RGB").save(self.record_dir / f"{self.frame_no:06d}.jpg", quality=88)
            self.frame_no += 1

    def render_worker(self) -> None:
        """All OpenGL work on one thread: an EGL context is bound to the thread that made it."""
        self.renderer = mujoco.Renderer(self.m, 720, 960)
        while True:
            reply = self.render_q.get()
            with self.lock:
                self.renderer.update_scene(self.d, camera="table")
                pixels = self.renderer.render().copy()
            reply.put(pixels)

    def snapshot_png(self, width: int = 640, height: int = 480) -> bytes:
        reply: queue.Queue = queue.Queue()
        self.render_q.put(reply)
        pixels = reply.get(timeout=10)
        with self.lock:
            lines = self.panel.lines()
            alarm = self.panel.alarm
            corners = [np.array([x, y, PANEL_TOP + 0.0005]) for x, y in
                       ((DISPLAY_X0, -0.095), (DISPLAY_X0, 0.095),
                        (DISPLAY_X1, 0.095), (DISPLAY_X1, -0.095))]
            pts = [self._project(c, width, height) for c in corners]
            labels = {n: self._project(np.array([x + 0.024, y, PANEL_TOP]), width, height)
                      for n, (x, y, _) in BUTTONS.items()}
        img = Image.fromarray(pixels)
        if (width, height) != (960, 720):
            img = img.resize((width, height), Image.LANCZOS)
        draw = ImageDraw.Draw(img)
        draw.polygon(pts, fill=(25, 60, 30) if not alarm else (70, 20, 20), outline=(10, 10, 10))
        h = abs(pts[2][1] - pts[0][1])
        size = max(10, int(h * 0.33))
        try:
            font = ImageFont.truetype("DejaVuSansMono-Bold.ttf", size)
            small = ImageFont.truetype("DejaVuSans-Bold.ttf", max(9, int(size * 0.7)))
        except OSError:
            font = small = ImageFont.load_default()
        x0, y0 = min(pts[0][0], pts[3][0]) + 0.08 * abs(pts[1][0] - pts[0][0]), min(pts[0][1], pts[1][1]) + h * 0.12
        draw.text((x0, y0), lines[0], fill=(150, 255, 150), font=font)
        draw.text((x0, y0 + h * 0.45), lines[1], fill=(150, 255, 150), font=font)
        for n, (lx, ly) in labels.items():
            tw = draw.textlength(n, font=small)
            draw.text((lx - tw / 2, ly), n, fill=(255, 255, 255), font=small)
        buf = io.BytesIO()
        img.save(buf, "PNG")
        return buf.getvalue()

    def snapshot_jpg(self) -> bytes:
        buf = io.BytesIO()
        Image.open(io.BytesIO(self.snapshot_png(960, 720))).convert("RGB").save(buf, "JPEG", quality=80)
        return buf.getvalue()


LIVE_PAGE = """<!doctype html><html><head><title>SO-101 panel sim</title>
<style>body{margin:0;background:#111;color:#ddd;font:14px sans-serif;text-align:center}
img{max-width:100%;height:auto}</style></head><body>
<img id="v" src="/frame.jpg"><div id="s">live view</div>
<script>
const v=document.getElementById('v'), s=document.getElementById('s');
async function loop(){
  while(true){
    try{
      const r=await fetch('/frame.jpg?'+Date.now()); const b=await r.blob();
      const u=URL.createObjectURL(b); const old=v.src; v.src=u;
      if(old.startsWith('blob:')) URL.revokeObjectURL(old);
      const p=await (await fetch('/panel')).json(); s.textContent=p.display.join('  |  ');
    }catch(e){ s.textContent='waiting for simulator...'; await new Promise(r=>setTimeout(r,1000)); }
  }
}
loop();
</script></body></html>"""


def serve_http(plant: Plant, port: int) -> None:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args) -> None:
            pass

        def _send(self, body: bytes, ctype: str) -> None:
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            if self.path.startswith("/live"):
                self._send(LIVE_PAGE.encode(), "text/html")
            elif self.path.startswith("/frame.jpg"):
                self._send(plant.snapshot_jpg(), "image/jpeg")
            elif self.path.startswith("/snapshot"):
                big = "big" in self.path
                self._send(plant.snapshot_png(960 if big else 640, 720 if big else 480), "image/png")
            elif self.path.startswith("/panel"):
                self._send(json.dumps(plant.panel.snapshot()).encode(), "application/json")
            elif self.path.startswith("/events"):
                self._send(json.dumps(plant.panel.events).encode(), "application/json")
            elif self.path.startswith("/tip"):
                with plant.lock:
                    self._send(json.dumps(plant.d.site("tip").xpos.tolist()).encode(), "application/json")
            else:
                self.send_error(404)

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length).decode() if length else ""
            if self.path.startswith("/record/start"):
                plant.record_dir = Path(body or "frames")
                plant.record_dir.mkdir(parents=True, exist_ok=True)
                plant.frame_no = 0
                self._send(b"{}", "application/json")
            elif self.path.startswith("/record/stop"):
                plant.record_dir = None
                self._send(b"{}", "application/json")
            elif self.path.startswith("/caption"):
                plant.caption = body
                self._send(b"{}", "application/json")
            elif self.path.startswith("/inject_alarm"):  # the "judge trips the alarm" moment
                plant.panel.force_alarm = True
                plant.panel.committed[2] = max(plant.panel.committed[2], 75)
                plant.panel.pending[2] = plant.panel.committed[2]
                self._send(b"{}", "application/json")
            else:
                self.send_error(404)

    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--work-directory", type=Path, default=Path("/tmp/rua-station"))
    parser.add_argument("--port", type=int, default=8800)
    args = parser.parse_args()
    plant = Plant()
    threading.Thread(target=serve_http, args=(plant, args.port), daemon=True).start()
    threading.Thread(target=plant.record_loop, daemon=True).start()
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
