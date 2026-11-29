"""Robot skills on top of the RUA SDK: park, hover, pick_at, drop_at.

Everything goes through Hebbian's StationClient: the station plans every move, checks
joint limits and self-collision, and stops on faults. Positions are table positions
in metres from table.json's frame; heights come from table.json too.

    async with Robot.connect("pick test") as robot:
        await robot.pick_at(0.21, 0.04)
        await robot.drop_at(0.18, -0.09)
        await robot.park()
"""

import asyncio
import math
import time
from contextlib import asynccontextmanager

from hebbian_rua import StationClient
from hebbian_rua.client.contract.station_api import ArmMode, GraspOrientation, PreviewRefused
from hebbian_rua.client.station_types import LeaseHeldElsewhere

from showme.table import gripper_for, in_safe_box, load_table

STATION = "http://127.0.0.1:8792"
PARK = [1.7, -1.6, 1.3, 1.4, 0.0]  # turned to the side, off the mat and out of the overhead view
YAWS = [90, -90, 0, 180, 45, -45, 135, -135]  # jaw twists to try, in degrees
LEASE_WAIT_S = 30  # how long to wait for another program to let go of the arm
TRAVEL_SPEED, SLOW_SPEED = 1.5, 0.8  # rad/s
OPEN, CLOSED = 1.0, 0.0


# RUA gives the jaws' twist in degrees up to 0.1.7 (jaw_yaw_degrees) and in radians from 0.1.8
# (jaw_yaw_radians). Our code works in degrees and goes through these two, so it runs on both.
YAW_IN_RADIANS = "jaw_yaw_radians" in GraspOrientation.model_fields


def pointing_down(yaw_degrees: float) -> GraspOrientation:
    """Jaws pointing straight down, twisted by yaw_degrees."""
    if YAW_IN_RADIANS:
        return GraspOrientation(approach="down", jaw_yaw_radians=math.radians(yaw_degrees))
    return GraspOrientation(approach="down", jaw_yaw_degrees=yaw_degrees)


def yaw_degrees(orientation: GraspOrientation) -> float:
    """The twist of an orientation, in degrees."""
    if YAW_IN_RADIANS:
        return round(math.degrees(orientation.jaw_yaw_radians), 3)
    return orientation.jaw_yaw_degrees


class SkillError(RuntimeError):
    """A move did not get where it should; the message says which and why."""


def jaw_direction(quaternion: list[float]) -> tuple[float, float]:
    """Horizontal unit vector from the fixed jaw toward the moving jaw, for a tool turned by
    `quaternion` (RUA order: x, y, z, w). The moving jaw closes along the tool's -x axis."""
    qx, qy, qz, qw = quaternion
    # first column of the rotation matrix = the tool's +x axis in the world
    ax = 1 - 2 * (qy * qy + qz * qz)
    ay = 2 * (qx * qy + qz * qw)
    n = (ax * ax + ay * ay) ** 0.5 or 1.0
    return -ax / n, -ay / n


class Robot:
    def __init__(self, station: StationClient, lease, arm_name: str) -> None:
        self.station = station
        self.lease = lease
        self.arm_name = arm_name  # from the station: "arm" in RUA 0.1.3, "follower" before
        self.arm = station.arm(arm_name)  # reads, previews, enable
        self.move = lease.arm(arm_name)  # motion needs the lease
        self.table = load_table()
        self.gripper, self.fixed_jaw = "stock", 0.0  # set from the station in connect()
        self._yaw_cache: dict[tuple[float, float], GraspOrientation] = {}
        self._warned_no_opening = False

    @classmethod
    @asynccontextmanager
    async def connect(cls, task: str = "show me once", server: str = STATION):
        async with StationClient(server) as station:
            try:  # the station's only arm, whatever this RUA version calls it
                arm_name = await station.resolve_arm_name()
            except ValueError as error:
                raise SystemExit(f"The RUA station has no single arm to use ({error}). "
                                 "Restart it: ./start.sh sorting (simulator) or ./start.sh real 1.") from None
            arm = station.arm(arm_name)
            # A program that just stopped can hold the arm for a few more seconds (until its
            # lease runs out), so wait for it rather than failing straight away.
            deadline = time.monotonic() + LEASE_WAIT_S
            while True:
                try:
                    holding = station.holding_lease(task)
                    lease = await holding.__aenter__()
                    break
                except LeaseHeldElsewhere as error:
                    if time.monotonic() > deadline:
                        raise SystemExit(
                            f"{error}. Only one program can move the arm at a time: stop the other "
                            "one with Ctrl+C in its terminal tab, then try again."
                        ) from None
                    print("waiting for the other program to let go of the arm...", flush=True)
                    await asyncio.sleep(2)
            try:
                if (await arm.state()).mode != ArmMode.holding:
                    enabled = await arm.enable()
                    if not enabled.completed:
                        raise SkillError(f"Could not enable the arm: {enabled.outcome.value} {enabled.detail}")
                robot = cls(station, lease, arm_name)
                description = getattr(await station.state(), "description", "") or ""
                robot.gripper, robot.fixed_jaw = gripper_for(description, robot.table)
                yield robot
            finally:
                await holding.__aexit__(None, None, None)

    async def _check(self, result, what: str) -> None:
        if not result.completed or result.was_limited:
            raise SkillError(f"{what}: {result.outcome.value} {result.detail or ''}".strip())

    async def down_orientation(self, x: float, y: float, yaw: float | None = None) -> GraspOrientation:
        """A jaw twist that reaches (x, y) pointing straight down, at both hover and grasp height.
        `yaw` forces one twist (degrees), for calibrate-arm."""
        key = (round(x, 3), round(y, 3), yaw)
        if key in self._yaw_cache:
            return self._yaw_cache[key]
        heights = (self.table["hover_height"], self.table["grasp_height"])
        for candidate in ([yaw] if yaw is not None else YAWS):
            o = pointing_down(candidate)
            reachable = True
            for z in heights:
                p = await self.arm.preview_pose([x, y, z], o)
                if isinstance(p, PreviewRefused) or not getattr(p.outcome, "within_tolerance", False):
                    reachable = False
                    break
            if reachable:
                self._yaw_cache[key] = o
                return o
        raise SkillError(f"({x:.3f}, {y:.3f}) can't be reached pointing straight down"
                         + (f" with the jaws at {yaw} degrees" if yaw is not None else ""))

    def _guard(self, x: float, y: float) -> None:
        if not in_safe_box(x, y, self.table):
            box = self.table["safe_box"]
            reach = f", {box['reach_r'][0] * 100:.0f}-{box['reach_r'][1] * 100:.0f} cm from the base" if "reach_r" in box else ""
            raise SkillError(f"({x:.3f}, {y:.3f}) is outside the work zone (x {box['x']}, y {box['y']}{reach})")

    async def park(self) -> None:
        """Move off the mat so the overhead camera sees everything."""
        await self._check(await self.move.move_to_joints(PARK, max_joint_speed=TRAVEL_SPEED), "park")

    async def grasp_pose(self, x: float, y: float, offset: float | None = None,
                         yaw: float | None = None) -> tuple[float, float, GraspOrientation]:
        """Where the tool must go, and how it is turned, so that a point `offset` from the
        fixed jaw toward the moving jaw is over (x, y), pointing straight down.

        RUA's tool point is the inner face of the fixed jaw, and the moving jaw closes toward
        it (gripper link +x, which is the tool's -x). To pick, the jaws go around the part with
        a little room (grasp_offset = half the part + 3 mm); once closed, the moving jaw has
        pushed the part against the fixed jaw, so a held part's centre is half a part from the
        fixed jaw, which is what drops use. Which way the jaws face depends on the twist, so it
        is read from RUA's own preview."""
        # offsets are measured from the fixed jaw; RUA's tool point is fixed_jaw from it
        d = (self.table["grasp_offset"] if offset is None else offset) - self.fixed_jaw
        z = self.table["table_z"] + self.table["grasp_height"]
        # table position -> the arm's own frame: correct for where its base really stands
        ox, oy = self.table.get("arm_offset", (0.0, 0.0))
        x, y = x - ox, y - oy
        # One twist at a time: where the tool goes depends on the twist (the jaws face the
        # other way at -90 than at 90), so choosing the twist afresh at each step could flip
        # between two twists forever near the edge of the reach. A twist fits when the tool
        # point it needs can be reached with that same twist.
        for candidate in ([yaw] if yaw is not None else YAWS):
            tx, ty = x, y
            try:
                for _ in range(4):
                    o = await self.down_orientation(tx, ty, candidate)
                    p = await self.arm.preview_pose([tx, ty, z], o)
                    dx, dy = jaw_direction(p.outcome.pose.quaternion)
                    nx, ny = x - d * dx, y - d * dy
                    if abs(nx - tx) < 2e-4 and abs(ny - ty) < 2e-4:
                        return round(tx, 4), round(ty, 4), o
                    tx, ty = nx, ny
            except SkillError:
                continue  # this twist can't reach the tool point it needs: try the next
        raise SkillError(f"no steady way to put the jaws around ({x:.3f}, {y:.3f})")

    async def jaw_axis(self, x: float, y: float, yaw: float | None = None) -> tuple[float, float]:
        """The direction the jaws close along (fixed jaw -> moving jaw) when working at (x, y)."""
        tx, ty, o = await self.grasp_pose(x, y, yaw=yaw)
        p = await self.arm.preview_pose([tx, ty, self.table["table_z"] + self.table["grasp_height"]], o)
        return jaw_direction(p.outcome.pose.quaternion)

    async def _tool_to(self, tool: tuple[float, float, GraspOrientation], height: float, speed: float, what: str) -> None:
        tx, ty, o = tool
        await self._check(await self.move.move_to_pose([tx, ty, self.table["table_z"] + height], o,
                                                       max_joint_speed=speed), what)

    async def hover(self, x: float, y: float, height: float | None = None) -> None:
        """Hover with the middle of the open jaws over (x, y)."""
        self._guard(x, y)
        h = self.table["hover_height"] if height is None else height
        await self._tool_to(await self.grasp_pose(x, y), h, TRAVEL_SPEED, f"hover over ({x:.3f}, {y:.3f})")

    async def pick_at(self, x: float, y: float, yaw: float | None = None) -> None:
        """Open just enough, hover with the jaws around (x, y), lower, close, lift straight up.

        Raises SkillError if the jaws closed on nothing (after reopening and lifting)."""
        self._guard(x, y)
        tool = await self.grasp_pose(x, y, yaw=yaw)
        hover, grasp = self.table["hover_height"], self.table["grasp_height"]
        await self._check(await self.move.set_gripper(self.table["grasp_opening"]), "open gripper")
        await self._tool_to(tool, hover, TRAVEL_SPEED, f"hover over ({x:.3f}, {y:.3f})")
        await self._tool_to(tool, grasp, SLOW_SPEED, "lower to grasp")
        closed = await self.move.set_gripper(CLOSED)  # stops on contact: "completed" either way
        if not closed.completed:
            raise SkillError(f"close gripper: {closed.outcome.value} {closed.detail or ''}")
        # Grip check: jaws that closed all the way hold nothing; an object stops them part-way.
        opening = (await self.arm.state()).gripper_opening
        if opening is None and not self._warned_no_opening:
            self._warned_no_opening = True
            print("WARNING: this arm doesn't report how far the gripper closed, so missed grabs "
                  "can't be noticed. Run show_me_once.py grip-check.", flush=True)
        if opening is not None and opening < self.table["grip_empty_below"]:
            await self._check(await self.move.set_gripper(self.table["grasp_opening"]), "open gripper")
            await self._tool_to(tool, hover, TRAVEL_SPEED, "lift")
            raise SkillError(f"missed: nothing in the gripper (it closed to {opening:.2f})")
        await self._tool_to(tool, hover, TRAVEL_SPEED, "lift")

    async def drop_at(self, x: float, y: float, yaw: float | None = None, gentle: bool = False) -> None:
        """Carry the held part so its centre is over (x, y), lower it, open, lift.
        A held part sits half a part from the fixed jaw (the moving jaw pushed it there).
        gentle: lower until the part almost touches the mat before letting go (place_height),
        for places without walls; otherwise it drops from drop_height (into the tray)."""
        self._guard(x, y)
        tool = await self.grasp_pose(x, y, offset=self.table["block_height"] / 2, yaw=yaw)
        height = self.table["place_height"] if gentle else self.table["drop_height"]
        await self._tool_to(tool, self.table["hover_height"], TRAVEL_SPEED, f"carry over ({x:.3f}, {y:.3f})")
        await self._tool_to(tool, height, SLOW_SPEED, "lower to place" if gentle else "lower to drop")
        await self._check(await self.move.set_gripper(self.table["grasp_opening"]), "open gripper")
        await self._tool_to(tool, self.table["hover_height"], TRAVEL_SPEED, "lift")

    async def set_gripper(self, opening: float) -> None:
        await self._check(await self.move.set_gripper(opening), "gripper")
