"""Checks that the hand demo's joint stream works with the installed RUA (simulator, 25 s).

    ./start.sh sorting                      # in one terminal, wait for READY
    uv run python studies/stream_check.py

Teaching by hand streams a new arm goal about 10 times a second (showme/mirror.py). This
drives that same code along a hand-like circle for 20 s, with no camera or hand needed, and
reports how closely the arm followed. RUA changed how streams are fed in 0.1.4, so run this
after updating RUA.
"""

import asyncio
import math
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from showme import mirror
from showme.skills import Robot

MAX_LAG = 0.6  # rad: trailing a moving hand by more than this is reported (it still follows)


class _Shared:  # the parts of mirror.Shared that Mirror.say uses
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.status: dict = {}


async def main() -> int:
    async with Robot.connect("stream check") as robot:
        await robot.park()
        m = mirror.Mirror.__new__(mirror.Mirror)  # only the streaming parts: no camera, no web page
        m.robot, m.shared, m.holding = robot, _Shared(), False
        m.stream_id, m.stream_sequence, m.stream_started, m.yaw = None, 0, 0.0, None
        m.hover = robot.table["table_z"] + robot.table["hover_height"]
        start, sent, streams, refused, worst, caught_up = time.monotonic(), 0, 0, 0, 0.0, False
        while time.monotonic() - start < 20:
            a = (time.monotonic() - start) * 0.6
            x, y = 0.18 + 0.04 * math.cos(a), 0.10 * math.sin(a)
            if m.stream_id and time.monotonic() - m.stream_started > mirror.STREAM_MAX_S:
                await m.end_stream(x, y)
            before = m.stream_id
            await m.stream_to(x, y)
            sent += 1
            streams += m.stream_id is not None and m.stream_id != before
            refused += m.stream_id is None
            goal = await m.joints_for(x, y)
            state = await robot.arm.state()
            behind = max(abs(p - q) for p, q in zip(state.measured_joints, goal, strict=False))
            caught_up = caught_up or behind < 0.1  # the first catch-up from the parked pose doesn't count
            if caught_up:
                worst = max(worst, behind)
            await asyncio.sleep(1 / mirror.RATE_HZ)
        await m.end_stream(x, y)
        await robot.park()
    api = "resend with id (RUA up to 0.1.3)" if mirror.OLD_STREAM_API else "goal updates (RUA 0.1.4 on)"
    print(f"Stream API: {api}. {sent} goals sent, {streams} streams started, {refused} refused, "
          f"arm at most {worst:.2f} rad behind.")
    if not caught_up:
        print("The arm never caught up with the moving goal.")
    ok = refused == 0 and caught_up
    if ok and worst >= MAX_LAG:
        print(f"Note: the arm trailed the moving goal by up to {worst:.2f} rad (more than {MAX_LAG}): "
              "it follows, but slowly near the base.")
    print("Hand streaming works." if ok else "Hand streaming is NOT working: see above.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
