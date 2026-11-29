"""doctor: check everything before a test session or on the morning of the day.

    uv run python show_me_once.py doctor                      # simulator
    uv run python show_me_once.py doctor --camera usb:1       # a USB webcam, no station needed
    uv run python show_me_once.py doctor --camera table       # the real camera through the station

Each check prints OK, WARN or FIX with what to do. It sends Gemini one tiny message per model,
to see which Gemini 4 models this key can use and how fast they answer. Nothing moves.
"""

from __future__ import annotations

import asyncio
import io
import json
import os
import shutil
import socket
import time
import urllib.request
from pathlib import Path

import numpy as np
from hebbian_rua.client.environment import load_environment
from PIL import Image

from showme import models
from showme.table import find_markers, load_table

HERE = Path(__file__).resolve().parent.parent
STATION = "http://127.0.0.1:8792"
MIN_FREE_GB = 2


class Report:
    def __init__(self) -> None:
        self.fixes = self.warnings = 0

    def ok(self, what: str) -> None:
        print(f"  OK    {what}")

    def warn(self, what: str, fix: str) -> None:
        self.warnings += 1
        print(f"  WARN  {what}\n        -> {fix}")

    def fix(self, what: str, fix: str) -> None:
        self.fixes += 1
        print(f"  FIX   {what}\n        -> {fix}")


def _check_setup(r: Report) -> None:
    print("Setup")
    try:
        import cv2  # noqa: F401
        import google.genai  # noqa: F401
        import imageio_ffmpeg  # noqa: F401
        import mujoco  # noqa: F401
        r.ok("Python packages installed")
    except ImportError as error:
        r.fix(f"missing package: {error.name}", "run: uv sync")
    free = shutil.disk_usage(HERE).free / 1e9
    if free >= MIN_FREE_GB:
        r.ok(f"{free:.0f} GB free on disk")
    else:
        r.warn(f"{free:.1f} GB free on disk", "free some space: videos and records need room")
    for port, what in ((8810, "hand page"), (8811, "agent page")):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                r.warn(f"port {port} ({what}) is already in use",
                       "another mirror or agent is still running: press Ctrl+C in its terminal")


def _check_gemini(r: Report) -> None:
    print("Gemini")
    load_environment()
    if not (HERE / ".env").exists():
        r.fix("no .env file", "run ./setup.sh: it asks for your Gemini key (typing is hidden) and saves it")
    if not os.environ.get("GEMINI_API_KEY"):
        r.fix("no GEMINI_API_KEY", "run ./setup.sh key and paste your Gemini key (typing is hidden)")
        return
    r.ok("GEMINI_API_KEY is set (not shown)")
    if os.environ.get("AGENT_MODEL"):
        r.warn(f"the agent uses AGENT_MODEL={os.environ['AGENT_MODEL']}, not Gemini",
               "for the hackathon, remove the AGENT_ lines from .env so the agent runs on Gemini 4")
    from google import genai
    from google.genai import errors
    client = genai.Client()
    for role, job in ((models.FAST, "agent steps, finding parts"), (models.DEEP, "learning the job")):
        for model in models.candidates(role):
            started = time.monotonic()
            try:
                client.models.generate_content(model=model, contents="Reply with the word OK.")
            except errors.APIError as error:
                if models.is_model_unavailable(error.code, str(error.message)):
                    models.mark_unavailable(model, str(error.message))
                    continue
                r.fix(f"{model}: Gemini refused ({error.code}) {str(error.message)[:120]}",
                      "403: give the key an API restriction in AI Studio; 429: quota used up, turn on billing")
                break
            except OSError as error:
                r.fix(f"can't reach Gemini: {error}", "check the internet connection, or switch to the phone hotspot")
                return
            seconds = time.monotonic() - started
            line = f"{role} steps ({job}) use {model}: answered in {seconds:.1f} s"
            if model == models.FALLBACK and model != models.DEFAULTS[role]:
                r.warn(line, f"{models.DEFAULTS[role]} isn't available to this key; Argon works, turn on billing "
                             "or ask the organisers about event credits")
            else:
                r.ok(line)
            break
        else:
            r.fix(f"no Gemini 4 model available for {role} steps", "turn on billing for the key in AI Studio")


from rua_sim.profile import is_simulator  # by the profile's driver, not its name


def _check_station(r: Report) -> dict | None:
    print("RUA station")
    try:
        state = json.load(urllib.request.urlopen(f"{STATION}/state", timeout=3))
    except OSError:
        r.warn("no station running", "./go.sh starts the simulator, ./go.sh real the real arm")
        return None
    arms = state.get("arms", [])
    follower = arms[0] if len(arms) == 1 else {}  # the only arm ("arm" in RUA 0.1.3, "follower" before)
    simulated = is_simulator(state.get("robot"))
    r.ok(f"station running ({'simulator' if simulated else 'real arm: ' + str(state.get('robot'))}), "
         f"arm {follower.get('mode', 'not found')}")
    from showme.table import gripper_for, load_table
    gripper, fixed_jaw = gripper_for(state.get("description", ""), load_table())
    r.ok({"stock": "gripper: stock SO-101 jaws",
          "soft-gripper-camera": f"gripper: Hebbian's soft gripper with wrist camera (grasps shift {fixed_jaw * 1000:.0f} mm)"}
         .get(gripper, f"gripper: {gripper}"))
    if follower.get("mode") in ("fault", "faulted"):
        r.fix("the arm is in a fault", "restart the station; if it repeats, power-cycle the arm")
    return state


async def _photo(camera_name: str) -> bytes:
    from showme.camera import OverheadCamera
    if camera_name.startswith("usb:") or camera_name == "sim":
        camera = OverheadCamera.from_name(camera_name)
        try:
            return await camera.jpeg()
        finally:
            camera.close()
    from hebbian_rua import StationClient
    async with StationClient(STATION) as station:
        return (await station.camera_jpeg(camera_name)).jpeg


def _check_camera(r: Report, camera_name: str, station_up: bool, practice: bool) -> None:
    print(f"Camera ({camera_name})")
    if camera_name != "sim" and not camera_name.startswith("usb:") and not station_up:
        r.fix(f"camera '{camera_name}' is read through the station, which isn't running",
              "start it with ./start.sh real 1, or use --camera usb:1")
        return
    if camera_name == "sim" and not station_up:
        r.warn("no simulator running", "./go.sh starts it")
        return
    try:
        jpeg = asyncio.run(_photo(camera_name))
    except (OSError, SystemExit, RuntimeError, ValueError) as error:
        r.fix(f"no picture from {camera_name}: {error}",
              "try usb:0 or usb:2; on a Mac allow camera access for the terminal in System Settings > Privacy")
        return
    rgb = np.array(Image.open(io.BytesIO(jpeg)).convert("RGB"))
    r.ok(f"picture {rgb.shape[1]}x{rgb.shape[0]}")
    table = load_table(HERE / "table_a4_practice.json") if practice else load_table()
    try:
        seen = sorted(find_markers(rgb, table))
    except ValueError:
        seen = []
    if len(seen) == 4:
        r.ok("all 4 mat markers seen")
    elif len(seen) >= 2:
        r.warn(f"only markers {seen} seen (2 is enough, 4 is safer)",
               "move the camera or the mat so all 4 corners are in view, and check for glare")
    else:
        r.fix(f"{len(seen)} of 4 mat markers seen",
              "put the whole printed mat in view, flat, without glare; the arm should be parked")


def _check_table(r: Report, real: bool) -> None:
    print("table.json")
    table = load_table()
    if not real:
        r.ok("simulator settings")
        return
    if table["grip_empty_below"] == 0.08:
        r.warn("grip_empty_below is still the default", "run: show_me_once.py grip-check --camera table")
    else:
        r.ok(f"grip_empty_below {table['grip_empty_below']} (measured)")
    if table.get("arm_offset", [0, 0]) == [0.0, 0.0]:
        r.warn("arm_offset is zero: not calibrated on this arm yet", "run: show_me_once.py calibrate-arm --camera table")
    else:
        r.ok(f"arm_offset {table['arm_offset']} (calibrated)")


def _check_arm_setup(r: Report) -> None:
    print("Real arm")
    from showme.arm_setup import check
    ready, lines = check()
    if ready:
        r.ok(lines[0])
    else:
        r.fix(lines[0], " ".join(lines[1:]) or "see ./go.sh real")


def doctor(camera_name: str = "sim", practice: bool = False) -> int:
    r = Report()
    _check_setup(r)
    _check_gemini(r)
    station = _check_station(r)
    real = (station is not None and not is_simulator(station.get("robot"))) or camera_name != "sim"
    if real and not practice:  # the practice mat is a camera-only test
        _check_arm_setup(r)
    _check_camera(r, camera_name, station is not None, practice)
    _check_table(r, real=station is not None and not is_simulator(station.get("robot")))
    print(f"\n{r.fixes} to fix, {r.warnings} warning(s)."
          + (" All good." if not (r.fixes or r.warnings) else ""))
    return r.fixes
