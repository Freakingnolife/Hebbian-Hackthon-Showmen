"""Mirror mode: the arm follows your hand; pinch to grab, pinch again to drop.

Hand tracking runs in the browser (Google's MediaPipe, from a CDN), so nothing extra
has to be installed and it works from any OS, including a Windows browser talking to
RUA inside WSL. The page posts the hand position here; this loop turns it into a
spot on the table and streams joint goals to RUA.

Open http://127.0.0.1:8810/hand, allow the camera, press "Start show", then:
  move your hand        the gripper follows above the table (inside the safe box)
  pinch (thumb+index)   grab what is under the gripper; pinch again to drop it
  "Stop show"           the arm parks and the Show record is saved in records/
"""

import asyncio
import json
import threading
import time
import uuid
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from hebbian_rua.client.contract.station_api import ArmMode, StationStreamJointsCommand

from showme.camera import OverheadCamera
from showme.skills import Robot, SkillError, yaw_degrees
from showme.table import TableMap, clamp_to_zone

RECORDS = Path(__file__).resolve().parent.parent / "records"
RATE_HZ = 10
STREAM_SPEED = 1.2  # rad/s while following
SMOOTHING = 0.35  # 0..1, share of each new hand reading taken (lower = smoother, slower)
# RUA up to 0.1.3 feeds a stream by resending stream_joints with its id (see Mirror.stream_to).
OLD_STREAM_API = "stream_command_id" in StationStreamJointsCommand.model_fields
STREAM_MAX_S = 8.0  # restart the joint stream this often (see Mirror.run)
HAND_TIMEOUT = 0.6  # s without a reading = hand lost: the arm holds still
EDGE = 0.2  # hand positions within 20% of the image edge map to the safe box edge


class Shared:
    """What the browser and the control loop share."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.hand = {"x": 0.5, "y": 0.5, "visible": False, "pinches": 0, "t": 0.0}
        self.requests: list[str] = []
        self.said: list[str] = []  # what the person explained out loud while showing
        self.status = {"mode": "idle", "holding": False, "message": "starting", "events": [], "record": None}


def hand_to_table(hx: float, hy: float, box: dict) -> tuple[float, float]:
    """Camera-image hand position (0..1) to a table spot inside the safe box.

    The page shows the camera mirrored, like a mirror. Moving your hand right on screen
    moves the arm to the right of the overhead image; moving it up moves the arm away.
    """
    def unit(v: float) -> float:
        return min(1.0, max(0.0, (v - EDGE) / (1 - 2 * EDGE)))

    right = unit(1 - hx)  # mirrored
    up = 1 - unit(hy)
    y = box["y"][1] - right * (box["y"][1] - box["y"][0])
    x = box["x"][0] + up * (box["x"][1] - box["x"][0])
    return clamp_to_zone(x, y, box)  # keep inside the arm's reach


class Mirror:
    def __init__(self, robot: Robot, camera: OverheadCamera, shared: Shared) -> None:
        self.robot, self.camera, self.shared = robot, camera, shared
        self.box = robot.table["safe_box"]
        self.hover = robot.table["table_z"] + robot.table["hover_height"]
        self.stream_id = None  # the running stream: its command id (RUA 0.1.3) or operation id (0.1.4 on)
        self.stream_sequence = 0
        self.yaw = None  # the jaws' twist while following the hand (see joints_for)
        self.stream_started = 0.0
        self.target: tuple[float, float] | None = None
        self.seen_pinches = 0
        self.holding = False
        self.showing = False
        self.events: list[dict] = []
        self.before: bytes | None = None
        self.table_map: TableMap | None = None

    def say(self, message: str, **extra) -> None:
        with self.shared.lock:
            self.shared.status.update(message=message, holding=self.holding,
                                      mode="showing" if self.showing else "idle",
                                      events=list(self.events), **extra)
        print(f"[mirror] {message}", flush=True)

    async def joints_for(self, x: float, y: float) -> list[float]:
        """Arm joints that hover the middle of the jaws over (x, y).

        Keeps the twist of the last goal while it still reaches: choosing afresh each time
        can flip it by 180 degrees between two goals near the edge of the reach, which swings
        the wrist half a turn while the hand barely moved.
        """
        try:
            tx, ty, o = await self.robot.grasp_pose(x, y, yaw=self.yaw)
        except SkillError:
            if self.yaw is None:
                raise
            tx, ty, o = await self.robot.grasp_pose(x, y)
        self.yaw = yaw_degrees(o)
        p = await self.robot.arm.preview_pose([tx, ty, self.hover], o)
        return list(p.outcome.pose.joints)

    async def stream_to(self, x: float, y: float) -> None:
        """Send the arm's next goal while following the hand.

        RUA changed how a joint stream is fed in 0.1.4. Up to 0.1.3, each goal is a new
        stream_joints command carrying the stream's id. From 0.1.4, the stream starts with one
        stream_joints command and later goals go to update_stream_goal with a rising sequence
        number. This speaks whichever the installed RUA has, so the hand demo works on both.
        """
        joints = await self.joints_for(x, y)
        opening = 0.0 if self.holding else 1.0
        if OLD_STREAM_API or self.stream_id is None:
            fields = {"stream_command_id": self.stream_id} if OLD_STREAM_API else {}
            cmd = StationStreamJointsCommand(joints=joints, max_joint_speed=STREAM_SPEED,
                                             gripper_opening=opening, **fields)
            operation = None if OLD_STREAM_API else uuid.uuid4()
            extra = {} if operation is None else {"operation_id": operation}
            answer = await self.robot.lease.send(self.robot.arm_name, cmd, **extra)
        else:
            self.stream_sequence += 1
            answer = await self.robot.lease.update_stream_goal(self.stream_id, self.stream_sequence, joints,
                                                               gripper_opening=opening)
        if type(answer).__name__ != "CommandAccepted":
            self.stream_id = None  # the stream ended (or was refused): the next goal starts a new one
            return
        if self.stream_id is None:
            self.stream_id = answer.records[0].record.command_id if OLD_STREAM_API else operation
            self.stream_sequence = 0
            self.stream_started = time.monotonic()

    async def end_stream(self, x: float, y: float) -> None:
        """Steer the stream onto (x, y), wait for the arm to get there, then let the stream end.

        Stopping a stream mid-motion leaves RUA's reference ahead of the arm, and the next
        move then starts with a jump. Settling first means the hand-over is smooth.
        """
        if self.stream_id is not None:
            goal = await self.joints_for(x, y)
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                await self.stream_to(x, y)
                state = await self.robot.arm.state()
                if max(abs(a - b) for a, b in zip(state.measured_joints, goal, strict=False)) < 0.02:
                    break
                await asyncio.sleep(1 / RATE_HZ)
            self.stream_id = None
        # A stream we stopped feeding (hand lost) still runs for a moment: always wait it out,
        # because RUA refuses any other move while it is active.
        deadline = time.monotonic() + 2.0
        while (await self.robot.arm.state()).mode == ArmMode.moving and time.monotonic() < deadline:
            await asyncio.sleep(0.05)

    async def start_show(self) -> None:
        self.say("parking to take the before photo")
        await self.robot.park()
        self.before = await self.camera.jpeg()
        try:
            self.table_map = TableMap.from_image(await self.camera.rgb(), self.robot.table)
        except ValueError as error:
            self.table_map = None
            self.say(f"warning: {error}")
        self.events, self.holding, self.showing = [], False, True
        with self.shared.lock:
            self.seen_pinches = self.shared.hand["pinches"]
            self.shared.said = []
        self.say("showing: move your hand; pinch to grab")

    async def stop_show(self) -> None:
        await self.end_stream(*(self.target or (0.18, 0.0)))
        self.showing = False
        self.say("parking to take the after photo")
        await self.robot.park()
        after = await self.camera.jpeg()
        folder = RECORDS / datetime.now().strftime("%Y%m%d-%H%M%S")
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "before.jpg").write_bytes(self.before or b"")
        (folder / "after.jpg").write_bytes(after)
        for event in self.events:
            if self.table_map:
                event["pixel_in_before"] = [round(v) for v in self.table_map.table_to_pixel(*event["xy"])]
        with self.shared.lock:
            said = " ".join(self.shared.said)
        (folder / "events.json").write_text(json.dumps({"events": self.events, "said": said}, indent=2))
        (RECORDS / "latest.txt").write_text(folder.name)
        self.say(f"saved the Show record in records/{folder.name}", record=folder.name)

    async def grab_or_drop(self) -> None:
        x, y = self.target
        await self.end_stream(x, y)
        if self.holding:
            self.say(f"dropping at ({x:.3f}, {y:.3f})")
            await self.robot.drop_at(x, y)
            self.events.append({"type": "drop", "xy": [round(x, 3), round(y, 3)]})
            self.holding = False
        else:
            self.say(f"grabbing at ({x:.3f}, {y:.3f})")
            await self.robot.pick_at(x, y)
            self.events.append({"type": "pick", "xy": [round(x, 3), round(y, 3)]})
            self.holding = True
        self.say("showing: move your hand; pinch to " + ("drop" if self.holding else "grab"))

    async def run(self) -> None:
        await self.robot.park()
        self.say("ready: press Start show on the hand page")
        while True:
            started = time.monotonic()
            with self.shared.lock:
                requests, self.shared.requests = self.shared.requests, []
                hand = dict(self.shared.hand)
            try:
                for request in requests:
                    if request == "start" and not self.showing:
                        await self.start_show()
                    elif request == "stop" and self.showing:
                        await self.stop_show()
                fresh = hand["visible"] and time.monotonic() - hand["t"] < HAND_TIMEOUT
                if self.showing and fresh:
                    x, y = hand_to_table(hand["x"], hand["y"], self.box)
                    if self.target:  # smooth the jitter out of the hand
                        x = self.target[0] + SMOOTHING * (x - self.target[0])
                        y = self.target[1] + SMOOTHING * (y - self.target[1])
                    self.target = (x, y)
                    if hand["pinches"] != self.seen_pinches:
                        self.seen_pinches = hand["pinches"]
                        await self.grab_or_drop()
                    else:
                        if self.stream_id and time.monotonic() - self.stream_started > STREAM_MAX_S:
                            # RUA 0.1.2's station crashes when one joint stream runs for about
                            # 20 s (found in testing), so settle and start a fresh stream well
                            # before that. The arm pauses for a moment; nothing else changes.
                            await self.end_stream(x, y)
                        await self.stream_to(x, y)
                elif self.stream_id is not None:
                    self.stream_id = None  # hand lost: stop sending; RUA ends the stream and holds
            except SkillError as error:
                self.stream_id = None
                if str(error).startswith("missed"):  # a pinch over empty table: not part of the show
                    self.say("missed: nothing grabbed. Move right over the block and pinch again")
                else:
                    self.say(f"move failed: {error}")
            await asyncio.sleep(max(0.0, 1 / RATE_HZ - (time.monotonic() - started)))


def serve(shared: Shared, port: int, loop: asyncio.AbstractEventLoop, camera: OverheadCamera) -> None:
    page = (Path(__file__).parent / "hand.html").read_bytes()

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
            if path in ("/", "/hand"):
                self._send(page, "text/html; charset=utf-8")
            elif path == "/status":
                with shared.lock:
                    body = json.dumps({**shared.status, "hand": shared.hand}).encode()
                self._send(body, "application/json")
            elif path == "/overhead.jpg":
                jpeg = asyncio.run_coroutine_threadsafe(camera.jpeg(), loop).result(timeout=10)
                self._send(jpeg, "image/jpeg")
            else:
                self._send(b"not found", "text/plain", 404)

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length) or b"{}") if length else {}
            path = self.path.split("?")[0]
            with shared.lock:
                if path == "/hand":
                    shared.hand.update(x=float(body.get("x", 0.5)), y=float(body.get("y", 0.5)),
                                       visible=bool(body.get("visible")), pinches=int(body.get("pinches", 0)),
                                       t=time.monotonic())
                elif path == "/said" and body.get("text"):
                    shared.said.append(str(body["text"])[:500])
                elif path in ("/show/start", "/show/stop"):
                    shared.requests.append(path.rsplit("/", 1)[1])
                else:
                    self._send(b"not found", "text/plain", 404)
                    return
            self._send(b"{}", "application/json")

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    server.serve_forever()


async def run_mirror(camera_name: str = "sim", port: int = 8810) -> None:
    shared = Shared()
    async with Robot.connect("mirror") as robot:
        camera = OverheadCamera.from_name(camera_name, robot.station)
        loop = asyncio.get_running_loop()
        threading.Thread(target=serve, args=(shared, port, loop, camera), daemon=True).start()
        print(f"[mirror] hand page: http://127.0.0.1:{port}/hand", flush=True)
        await Mirror(robot, camera, shared).run()
