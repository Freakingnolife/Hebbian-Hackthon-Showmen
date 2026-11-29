"""The agent: an AI model does the job itself by writing short Python cells against `robo`.

The design follows PyRUA-Lean (DAGroup-PKU, Apache-2.0): rather than one tool call per move,
the model writes a small Python cell; we run it; the printed output, any error and the newest
photo go back to the model; it writes the next cell, until it calls robo.done(). The cells can
loop and retry, so a whole job takes few model calls.

The model only ever gets `robo` (our tested skills, each with reach checks), a few safe
builtins and `math`. It never moves motors directly.

Which model ("the brain") is chosen in .env, through the OpenAI-compatible chat API that
Gemini, OpenRouter and a local vLLM all speak:

    AGENT_BASE_URL   default: Gemini's  https://generativelanguage.googleapis.com/v1beta/openai
                     OpenRouter:        https://openrouter.ai/api/v1
                     your own vLLM:     http://<host>:8000/v1
    AGENT_MODEL      default: the FAST Gemini 4 model (showme/models.py: gemini-4-hydrogen,
                     falling back to gemini-4-argon if the key can't use it)
    AGENT_API_KEY    default: GEMINI_API_KEY (leave empty for a local vLLM without a key)

--fake-brain uses a scripted stand-in instead of a model (simulator only), to test the
tools and the loop without any key.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import io
import json
import math
import os
import re
import threading
import time
import traceback
import urllib.request
from datetime import datetime
from pathlib import Path

import numpy as np
from hebbian_rua.client.environment import load_environment
from PIL import Image, ImageDraw, ImageFont

from showme import models
from showme.camera import OverheadCamera
from showme.final_check import agreement, final_check
from showme.gemini import _blob, _mark, closeup
from showme.library import answers as kept_answers
from showme.library import remember
from showme.refine import refine
from showme.report import build_report
from showme.skills import Robot, SkillError
from showme.stage import stage_status
from showme.table import TableMap, in_safe_box, in_zone, ok_slots, tray_slots
from showme.watch import area_at, to_rgb, watch_point

MAX_TURNS = 20
CELL_TIMEOUT_S = 120
MAX_MISSES = 3        # misses at one spot before the agent must ask or move on
MISS_SPOT_M = 0.02    # "the same spot" = within about 2 cm
STUCK_TURNS = 3       # the same error this many turns in a row = stuck
PLAN_MATCH_M = 0.02   # a pick or place counts as "in the plan" within about 2 cm
MAX_CLOSEUPS = 4      # close-ups of grabbed parts sent with a hand demo
PLAN_PAUSE_S = 2.0    # how long a new plan stays on screen before the arm moves (when watched)

SYSTEM_PROMPT = """You control a real SO-101 robot arm above a table by writing Python.

Every reply: one or two short lines of thinking, then exactly one ```python``` code block.
We run the block and send back what it printed, any error, and the newest photo.

You have one object, `robo`:
- robo.look() -> takes an overhead photo; you see it in the next message. The arm moves out
  of the way first. Returns the photo size as (width, height).
- robo.to_table(y, x, height={part_m}) -> (X, Y) in metres. Converts a point in the NEWEST photo,
  given as y, x on a 0-1000 scale (0, 0 = top-left corner of the photo), to a table position.
  `height` is how high that point is above the table: {part_m} for the top of a part ({part_mm} mm cubes),
  0 for a spot on the mat or the floor of a low tray.
- robo.pick_at(X, Y) -> True if it is now holding something, False if it missed (the gripper
  closed on nothing and has reopened). Point at the CENTRE of the part's top face.
- robo.place_at(X, Y) -> puts down what it holds at that table position.
- robo.show_plan(moves) -> draws your plan on the newest photo for the people watching, before
  anything moves. `moves` is a list of (pick, place) or (pick, place, "label"); pick and place
  are (X, Y) table positions; use None as pick for a part you are already holding.
  Returns "approved", or the person's reply if they asked for a change.
- robo.ask_human(question) -> asks the person at the table; returns their answer as text.
  Ask one clear question, e.g. "This part has a blue mark I have not seen before:
  should it go in the OK area or in the reject tray?"
- robo.done(summary) -> ends the job. Call it only when a fresh photo shows the job is done.

Rules:
- Show the plan before moving: pick_at and place_at refuse any spot that is not in your
  latest robo.show_plan (within 2 cm). To change course, show a new plan first.
- The arm can only reach X 0.13 to 0.23 and Y -0.13 to 0.13 (metres). Outside that the
  tools refuse with an error; do not try to work around it.
- Photo directions: the arm's base is at the bottom of the photo. Up in the photo is +X
  (away from the arm); left in the photo is +Y.
- print() what you want to know; printed text comes back to you. Always print what
  pick_at returns. When you are confident, do several steps in one cell (for example: pick,
  check it is holding, place); each model call is slow, so fewer, fuller cells are better.
- pick_at and place_at check themselves: after a miss or a placement a fresh photo comes back
  automatically. Use it: if a part did not land where you meant, pick it up again and fix it.
- After 3 misses at one spot, pick_at refuses there: ask the person or move on.
- The mat has three areas in a row: NEW PARTS (left in the photo), OK (middle), and the
  reject tray (right). {layout}
- Only pick parts from the NEW PARTS area: the open gripper needs several centimetres of free
  space beside a part, and only there is it kept clear. If a part needs moving from anywhere else,
  ask the person to put it in the NEW PARTS area.
- Never put a part on top of another: use a free spot.
- If you are unsure what the job means, where something goes, or something unexpected is
  in the way, use robo.ask_human. Never guess when a wrong move could break something.
- You may only use robo, math, and basic Python (no imports, no files)."""

SAFE_BUILTINS = {name: __builtins__[name] if isinstance(__builtins__, dict) else getattr(__builtins__, name)
                 for name in ("abs", "all", "any", "bool", "dict", "enumerate", "float", "int", "isinstance",
                              "len", "list", "max", "min", "print", "range", "round", "sorted", "str", "sum",
                              "tuple", "zip", "Exception", "ValueError", "RuntimeError")}


class JobDone(Exception):
    """Raised by robo.done() to end the cell and the job."""


def system_prompt(table: dict | None = None) -> str:
    """The agent's instructions, with the OK spots from table.json."""
    from showme.table import load_table
    table = table or load_table()
    a, b = ok_slots(table)
    part = table["block_height"]
    spacing = 1000 * (table["tray"]["inner"] / 2 - part / 2 - 0.008) * 2  # tray_slots' spacing
    layout = (f"The OK area's two spots are ({a[0]:.3f}, {a[1]:.3f}) and ({b[0]:.3f}, {b[1]:.3f}). "
              f"In the tray, use free spots about {spacing:.0f} mm apart, inside its walls.")
    return (SYSTEM_PROMPT.replace("{layout}", layout).replace("{part_m}", f"{part:g}")
            .replace("{part_mm}", f"{part * 1000:.0f}"))


def _xy(spot) -> str:
    return "held part" if spot is None else f"({spot[0]:.3f}, {spot[1]:.3f})"


class Robo:
    """What the model sees. Every method is synchronous for the model and runs our async skills
    on the robot's event loop."""

    def __init__(self, robot: Robot, camera: OverheadCamera, loop: asyncio.AbstractEventLoop,
                 folder: Path, ask_human=None, show=None, approve_plans: bool = False,
                 plan_pause: float = 0.0, answers=None) -> None:
        self._robot, self._camera, self._loop, self._folder = robot, camera, loop, folder
        self._ask_human = ask_human
        self._answers = answers  # a queue the person's answer arrives on: pointing puts its answer there too
        self.extra_images: list[bytes] = []  # pictures for the model with the next output (a pointed-at part)
        self.known: list[dict] = kept_answers(folder.parent)  # what the person answered on earlier runs of this skill
        self._pointed_crop: bytes | None = None
        self._show = show or (lambda jpeg: None)  # puts a picture on the agent page
        self._approve_plans, self._plan_pause = approve_plans, plan_pause
        self._plan: list[dict] = []  # the latest plan's moves: pick, place, label, done
        self.plans_shown = 0
        self.photo: bytes | None = None
        self._map: TableMap | None = None
        self._rgb: np.ndarray | None = None
        self._size = (0, 0)
        self.photos_taken = 0
        self.summary: str | None = None
        self.log: list[str] = []
        self.misses: dict[tuple[int, int], int] = {}
        self.stats = {"picks": 0, "misses": 0, "places": 0, "questions": 0, "plans": 0, "refused": 0}

    def _run(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout=CELL_TIMEOUT_S)

    def look(self):
        async def snap():
            await self._robot.park()
            return await self._camera.jpeg()
        self.photo = self._run(snap())
        rgb = np.array(Image.open(io.BytesIO(self.photo)).convert("RGB"))
        self._map = TableMap.from_image(rgb, self._robot.table)
        self._rgb = rgb
        self._size = (rgb.shape[1], rgb.shape[0])
        self.photos_taken += 1
        (self._folder / f"photo_{self.photos_taken}.jpg").write_bytes(self.photo)
        self._show(self.photo)
        self.log.append(f"look -> photo {self.photos_taken}")
        return self._size

    def to_table(self, y, x, height=None):
        if self._map is None:
            raise RuntimeError("Call robo.look() first: positions come from the newest photo.")
        if height is None:  # the top of one of our parts
            height = self._robot.table["block_height"]
        X, Y = self._map.point_to_table([float(y), float(x)], float(height))
        if float(height) > 0:  # the top of a part: find its exact centre (showme/refine.py)
            X, Y, why = refine(self._rgb, self._map, X, Y, float(height))
            self.log.append(f"to_table({float(y):.0f}, {float(x):.0f}) {why}")
        return round(X, 3), round(Y, 3)

    def show_plan(self, moves):
        """Dry run: draw every planned move on the newest photo and show it before anything
        moves. With approve_plans, wait for the person's OK. Picks and places outside the latest
        plan are refused, so the arm never does something it hasn't shown first."""
        if self._map is None:
            raise RuntimeError("Call robo.look() first: the plan is drawn on the newest photo.")
        plan = []
        for move in moves:
            if not isinstance(move, (list, tuple)) or len(move) not in (2, 3):
                raise ValueError("Each move is (pick, place) or (pick, place, 'label'); pick may be None.")
            pick = None if move[0] is None else (float(move[0][0]), float(move[0][1]))
            place = (float(move[1][0]), float(move[1][1]))
            for spot in (pick, place):
                if spot is not None and not in_safe_box(*spot, self._robot.table):
                    raise ValueError(f"({spot[0]:.3f}, {spot[1]:.3f}) is outside the arm's reach.")
            plan.append({"pick": pick, "place": place, "label": str(move[2]) if len(move) == 3 else "",
                         "done": False})
        self.plans_shown += 1
        self.stats["plans"] += 1
        drawing = self._draw_plan(plan)
        (self._folder / f"plan_{self.plans_shown}.jpg").write_bytes(drawing)
        self._show(drawing)
        self.log.append(f"show_plan -> plan {self.plans_shown}: " + "; ".join(
            f"{_xy(m['pick'])} -> {_xy(m['place'])} {m['label']}".strip() for m in plan))
        if self._approve_plans:
            answer = str(self._ask_human("My plan is on the agent page: numbered arrows, pick -> place. "
                                         "Go ahead? Say yes, or tell me what to change."))
            self.log.append(f"  plan answer: {answer}")
            if not answer.strip().lower().startswith(("y", "ok", "go", "sure")):
                self._plan = []
                print(f"Plan not approved. The person said: {answer}")
                return answer
        elif self._plan_pause:
            time.sleep(self._plan_pause)
        self._plan = plan
        print(f"plan {self.plans_shown} shown: {len(plan)} move(s); you may carry it out now.")
        return "approved"

    def _draw_plan(self, plan: list[dict]) -> bytes:
        img = Image.open(io.BytesIO(self.photo)).convert("RGB")
        draw = ImageDraw.Draw(img)
        size = max(14, img.width // 45)
        font = ImageFont.load_default(size=size)
        height = self._robot.table["block_height"]
        for i, move in enumerate(plan, 1):
            to = self._map.table_to_pixel_at(*move["place"], 0.0)
            if move["pick"] is not None:
                frm = self._map.table_to_pixel_at(*move["pick"], height)
                draw.line([frm, to], fill=(255, 200, 0), width=max(3, size // 5))
                ax, ay = to[0] - frm[0], to[1] - frm[1]
                n = math.hypot(ax, ay) or 1
                ux, uy = ax / n, ay / n
                tip = (to[0] - ux * size * 0.6, to[1] - uy * size * 0.6)
                draw.polygon([tip, (tip[0] - ux * size + uy * size * 0.5, tip[1] - uy * size - ux * size * 0.5),
                              (tip[0] - ux * size - uy * size * 0.5, tip[1] - uy * size + ux * size * 0.5)],
                             fill=(255, 200, 0))
                draw.ellipse([frm[0] - size * 0.6, frm[1] - size * 0.6, frm[0] + size * 0.6, frm[1] + size * 0.6],
                             outline=(0, 220, 90), width=max(3, size // 5))
                draw.text((frm[0] + size * 0.8, frm[1] - size), f"{i} {move['label']}".strip(), fill=(0, 220, 90),
                          font=font, stroke_width=2, stroke_fill=(0, 0, 0))
            draw.rectangle([to[0] - size * 0.5, to[1] - size * 0.5, to[0] + size * 0.5, to[1] + size * 0.5],
                           outline=(0, 170, 255), width=max(3, size // 5))
        draw.text((size // 2, size // 2), "PLAN (nothing has moved yet)", fill=(255, 200, 0), font=font,
                  stroke_width=2, stroke_fill=(0, 0, 0))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=90)
        return buf.getvalue()

    def _in_plan(self, kind: str, X: float, Y: float) -> dict | None:
        for move in self._plan:
            if not move["done"] and move[kind] is not None and math.dist(move[kind], (X, Y)) <= PLAN_MATCH_M:
                return move
        return None

    def _refuse(self, what: str, X: float, Y: float) -> None:
        self.stats["refused"] += 1
        self.log.append(f"{what}({X:.3f}, {Y:.3f}) refused: not in the plan")
        print(f"{what}({X:.3f}, {Y:.3f}) refused: that spot is not in your latest plan. Show the plan first "
              "with robo.show_plan([...]); nothing moved.")

    def pick_at(self, X, Y):
        """Self-checking pick: a miss takes a fresh photo at once, and the third miss at the
        same spot tells the model to stop trying there (ask the person or move on)."""
        if self._in_plan("pick", float(X), float(Y)) is None:
            self._refuse("pick_at", float(X), float(Y))
            return False
        spot = (round(float(X) / MISS_SPOT_M), round(float(Y) / MISS_SPOT_M))
        if self.misses.get(spot, 0) >= MAX_MISSES:
            print(f"pick_at({X:.3f}, {Y:.3f}) refused: already missed {MAX_MISSES} times here. "
                  "Ask the person with robo.ask_human, or move on to another part.")
            return False
        try:
            self._run(self._robot.pick_at(float(X), float(Y)))
        except SkillError as error:
            if not str(error).startswith("missed"):
                raise
            self.misses[spot] = self.misses.get(spot, 0) + 1
            self.stats["misses"] += 1
            self.log.append(f"pick_at({X:.3f}, {Y:.3f}) -> missed ({self.misses[spot]} at this spot)")
            self.look()
            print(f"pick_at({X:.3f}, {Y:.3f}) missed: the gripper closed on nothing "
                  f"(miss {self.misses[spot]} of {MAX_MISSES} here). A fresh photo is attached: "
                  "find the part's centre again before retrying.")
            return False
        self.stats["picks"] += 1
        self.log.append(f"pick_at({X:.3f}, {Y:.3f}) -> holding")
        return True

    def place_at(self, X, Y):
        """Self-checking place: puts the part down, then takes a photo so the model can see
        where it really landed."""
        move = self._in_plan("place", float(X), float(Y))
        if move is None:
            self._refuse("place_at", float(X), float(Y))
            return
        gentle = in_zone(float(X), float(Y), self._robot.table["ok_zone"])  # no walls: lower it gently
        self._run(self._robot.drop_at(float(X), float(Y), gentle=gentle))
        move["done"] = True
        self.stats["places"] += 1
        self.log.append(f"place_at({X:.3f}, {Y:.3f})")
        self.look()
        print(f"placed at ({X:.3f}, {Y:.3f}); a fresh photo is attached: check it landed where you meant.")

    def ask_human(self, question):
        self.stats["questions"] += 1
        self.log.append(f"ask_human: {question}")
        asked = str(question)
        self._pointed_crop = None
        pointing = None
        stop = threading.Event()
        if self._answers is not None:  # the person may also answer by pointing on the mat
            pointing = asyncio.run_coroutine_threadsafe(self._answer_by_pointing(stop), self._loop)

            def deliver(future):
                if not stop.is_set() and not future.cancelled() and future.exception() is None and future.result():
                    self._answers.put(future.result())
            pointing.add_done_callback(deliver)
            question = f"{question}\n(Type the answer, or point on the mat: at the part, then at where it goes.)"
        try:
            answer = str(self._ask_human(str(question)))
        finally:
            stop.set()
            if pointing:
                pointing.cancel()
        self.log.append(f"  answer: {answer}")
        if answer.strip():  # kept with the skill: next time the robot knows (showme/library.py)
            pointed, kept = None, answer
            area = re.search(r"then at the (.+?):", answer) if answer.startswith("(answered by pointing)") else None
            if area and self._pointed_crop:  # keep the meaning, not this run's coordinates
                pointed = self._pointed_crop
                kept = (f"(answered by pointing) Parts like the one in the close-up go in the {area.group(1)}.")
            remember(self._folder.parent, asked, kept, pointed)
            self.known.append({"question": asked, "answer": kept})
        return answer

    def known_answer(self, words: str) -> str | None:
        """An earlier answer whose question mentions these words (e.g. 'blue mark'), or None."""
        for kept in reversed(self.known):
            if words.lower() in kept["question"].lower():
                return kept["answer"]
        return None

    async def _answer_by_pointing(self, stop) -> str:
        """Watch the mat for a pointing finger: first at a part, then at the area it goes in.
        Returns the answer in words; the close-up of the part goes to the model as a picture."""
        table = self._robot.table
        await self._robot.park()  # out of the way, and the still picture to compare against
        ref_jpeg = await self._camera.jpeg()
        ref = to_rgb(ref_jpeg)
        table_map = TableMap.from_image(ref, table)
        part = table["block_height"]
        x1, y1, _ = await watch_point(self._camera.jpeg, ref, table_map, part, stop=stop.is_set)
        px, py, _ = refine(ref, table_map, x1, y1, part)  # the centre of the part pointed at
        u, v = table_map.table_to_pixel_at(px, py, part)
        crop = closeup(ref_jpeg, u, v, "pointed at")
        print(f"[pointing] the part at ({px:.3f}, {py:.3f}): now point at where it goes", flush=True)
        while True:
            x2, y2, _ = await watch_point(self._camera.jpeg, ref, table_map, 0.0, away_from=(x1, y1), stop=stop.is_set)
            area = area_at(x2, y2, table)
            if area and area != "NEW PARTS area":
                break
            print("[pointing] point at the OK area or the reject tray", flush=True)
        if stop.is_set():
            return ""
        n = len(list(self._folder.glob("pointed_*.jpg"))) + 1
        (self._folder / f"pointed_{n}.jpg").write_bytes(crop)
        self.extra_images.append(crop)
        self._pointed_crop = crop
        self.log.append(f"  pointed: part at ({px:.3f}, {py:.3f}) -> {area}")
        print(f"[pointing] -> {area}", flush=True)
        return (f"(answered by pointing) The person pointed at the part at ({px:.3f}, {py:.3f}), then at the {area}: "
                f"parts like that one go in the {area}. A close-up of the part they pointed at is attached: "
                "use it as the example of this kind of part.")

    def done(self, summary=""):
        self.summary = str(summary)
        raise JobDone(self.summary)

    # simulator-only helpers for the scripted stand-in brain (never shown to a model)
    def _fake_parts(self):
        """Parts on the table that are not yet sorted, with their mark, from the simulator;
        the free OK spots; the free tray spots."""
        s = json.load(urllib.request.urlopen("http://127.0.0.1:8800/state", timeout=5))
        size = self._robot.table["block_height"]

        def free(spots, where):
            taken = [b["xy"] for b in s["blocks"].values() if b["on_table"] and b[where]]
            return [spot for spot in spots if all(math.dist(spot, xy) >= size for xy in taken)]

        return ([(name, b["xy"], b["mark"]) for name, b in s["blocks"].items()
                 if b["on_table"] and not b["in_ok"] and not b["in_tray"]],
                free(ok_slots(self._robot.table), "in_ok"), free(tray_slots(s["tray"], self._robot.table), "in_tray"))

    def _fake_find(self, colour):
        rgb = np.array(Image.open(io.BytesIO(self.photo)).convert("RGB"))
        found = _blob(rgb, colour)
        if found is None:
            return None
        h, w = rgb.shape[:2]
        return round(found[0] / h * 1000), round(found[1] / w * 1000)


PRIVATE = re.compile(r"(\._|__|\bimport\b|\bexec\b|\beval\b|\bopen\b|\bgetattr\b)")


def run_cell(code: str, robo: Robo, trusted: bool = False) -> tuple[str, bool]:
    """Run one cell; return (what it printed + any error, job finished?).

    A model's cell may only use robo's public methods: anything reaching for private parts
    (robo._robot, dunders, imports, getattr) is refused before it runs, so the model can't
    get at the motors behind our safety checks."""
    if not trusted and (bad := PRIVATE.search(code)):
        return f"REFUSED: '{bad.group(0)}' is not allowed. Use only robo's methods, math and basic Python.", False
    out = io.StringIO()
    namespace = {"__builtins__": SAFE_BUILTINS, "robo": robo, "math": math}
    finished = False
    with contextlib.redirect_stdout(out):
        try:
            exec(compile(code, "<cell>", "exec"), namespace)
        except JobDone:
            finished = True
        except Exception as error:  # the model sees the error and can fix its code
            line = traceback.extract_tb(error.__traceback__)[-1].lineno
            print(f"ERROR on line {line}: {type(error).__name__}: {error}")
    return out.getvalue().strip() or "(no output)", finished


def extract_code(reply: str) -> str | None:
    match = re.search(r"```(?:python)?\s*\n(.*?)```", reply, re.S)
    return match.group(1) if match else None


# -- the agent page: watch the agent and answer its questions -----------------------
PAGE_PORT = 8811


def _lan_address() -> str:
    """This computer's address on the local network (no packet is sent)."""
    import socket
    with contextlib.suppress(OSError), socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    return "this-computer's-address"


class AgentPage:
    """http://127.0.0.1:8811/agent shows the agent's steps and newest photo, and is where a
    person answers robo.ask_human (typed, or spoken in Chrome/Edge). A typed answer in the
    terminal also works."""

    def __init__(self, port: int = PAGE_PORT) -> None:
        import queue
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        self.turns: list[dict] = []
        self.state = "starting"
        self.question: str | None = None
        self.answers: "queue.Queue[str]" = queue.Queue()
        self.photo: bytes = b""
        self.photo_n = 0
        self.finished = False
        self.report: bytes = b""
        self.robo: Robo | None = None  # the running job's robo, for the big-screen view
        self.job = ""                  # the job as taught, in words
        self.started = 0.0
        self.table: dict = {}
        self.live = ""                 # simulator only: a live picture of the arm, for the big screen
        page = (Path(__file__).parent / "agent.html").read_bytes()
        stage = (Path(__file__).parent / "stage.html").read_bytes()
        me = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass

            def _send(self, body: bytes, ctype: str) -> None:
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:
                path = self.path.split("?")[0]
                if path in ("/", "/agent"):
                    self._send(page, "text/html")
                elif path == "/status":
                    self._send(json.dumps({"state": me.state, "turns": me.turns, "question": me.question,
                                           "photo": me.photo_n, "finished": me.finished,
                                           "report": bool(me.report)}).encode(),
                               "application/json")
                elif path == "/stage":
                    self._send(stage, "text/html")
                elif path == "/stage-status":
                    self._send(json.dumps(stage_status(me, me.table, time.monotonic())).encode(), "application/json")
                elif path == "/photo.jpg":
                    self._send(me.photo, "image/jpeg")
                elif path == "/live.jpg" and me.live:
                    # simulator only: pass the arm's live picture through, so laptops on the Wi-Fi
                    # (SMO_SHARE=1) see it too; the simulator itself stays on this computer only
                    try:
                        with urllib.request.urlopen(me.live, timeout=2) as frame:
                            self._send(frame.read(), "image/jpeg")
                    except OSError:
                        self.send_error(503)
                elif path == "/report.html" and me.report:
                    self._send(me.report, "text/html")
                else:
                    self.send_error(404)

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}") if length else {}
                if self.path.startswith("/answer") and body.get("text"):
                    me.answers.put(str(body["text"]))
                self._send(b"{}", "application/json")

        try:
            # SMO_SHARE=1: teammates on the same Wi-Fi can open the big screen on their own laptops
            server = ThreadingHTTPServer(("0.0.0.0" if os.environ.get("SMO_SHARE") else "127.0.0.1", port), Handler)
        except OSError:
            print(f"[agent] port {port} is busy: the agent page is off (answer in the terminal)", flush=True)
            return
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        print(f"[agent] watch and answer at http://127.0.0.1:{port}/agent "
              f"(big screen: http://127.0.0.1:{port}/stage)", flush=True)
        if os.environ.get("SMO_SHARE"):
            print(f"[agent] teammates on the same Wi-Fi: http://{_lan_address()}:{port}/stage", flush=True)

    def show(self, jpeg: bytes) -> None:
        """Put a picture on the page: the newest photo, or a plan drawn on it."""
        self.photo, self.photo_n = jpeg, self.photo_n + 1

    def ask(self, question: str) -> str:
        """Wait for an answer from the page or the terminal, whichever comes first."""
        import sys
        import threading
        self.question = question
        print(f"\n[robot asks] {question}\n(answer on the agent page, or type it here and press Enter)", flush=True)
        if sys.stdin and sys.stdin.isatty():
            threading.Thread(target=lambda: self.answers.put(sys.stdin.readline().strip()), daemon=True).start()
        answer = self.answers.get()
        self.question = None
        return answer


# -- brains ---------------------------------------------------------------------------
REPLY_DEADLINE_S = 150  # the longest one model reply may take, start to finish


def _read_reply(request: urllib.request.Request, deadline_s: float) -> str:
    """Send one chat request and return the reply text, giving up after deadline_s IN TOTAL.

    A plain socket timeout is not enough: while a free model is queued, OpenRouter keeps the
    connection alive by sending blank padding, so no single read ever times out and a call can
    hang for hours. Reading in small pieces lets us check the clock between them."""
    deadline = time.monotonic() + deadline_s
    with urllib.request.urlopen(request, timeout=30) as response:
        chunks = []
        while True:
            if time.monotonic() > deadline:
                raise TimeoutError
            chunk = response.read1(4096)  # returns what has arrived, so the clock is checked often
            if not chunk:
                break
            chunks.append(chunk)
    return json.loads(b"".join(chunks))["choices"][0]["message"]["content"] or ""


class ChatBrain:
    """Any OpenAI-compatible chat endpoint: Gemini, OpenRouter, a local vLLM."""

    def __init__(self) -> None:
        load_environment()
        self.base_url = os.environ.get("AGENT_BASE_URL",
                                       "https://generativelanguage.googleapis.com/v1beta/openai").rstrip("/")
        self.fixed_model = bool(os.environ.get("AGENT_MODEL"))  # chosen by hand: no fallback
        self.model = os.environ.get("AGENT_MODEL") or models.model_for(models.FAST)
        self.key = os.environ.get("AGENT_API_KEY", os.environ.get("GEMINI_API_KEY", ""))
        self.messages: list[dict] = [{"role": "system", "content": system_prompt()}]

    @staticmethod
    def _image(jpeg: bytes) -> dict:
        return {"type": "image_url",
                "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()}}

    def next_cell(self, text: str, images: list[bytes]) -> str:
        self.messages.append({"role": "user", "content": [{"type": "text", "text": text},
                                                          *(self._image(j) for j in images)]})
        headers = {"Content-Type": "application/json"}
        if self.key:
            headers["Authorization"] = f"Bearer {self.key}"
        attempt = 0
        while True:
            attempt += 1
            request_body = {"model": self.model, "messages": self.messages, "temperature": 0.2}
            if os.environ.get("GEMINI_THINKING"):  # how long the model thinks first; see showme/gemini.py
                request_body["reasoning_effort"] = os.environ["GEMINI_THINKING"].strip().lower()
            body = json.dumps(request_body).encode()
            request = urllib.request.Request(f"{self.base_url}/chat/completions", data=body, headers=headers)
            try:
                reply = _read_reply(request, deadline_s=REPLY_DEADLINE_S)
                break
            except TimeoutError:
                if attempt < 3:
                    print(f"[brain] no reply within {REPLY_DEADLINE_S} s, asking again", flush=True)
                    continue
                raise SystemExit(f"The model gave no reply within {REPLY_DEADLINE_S} s, 3 times. "
                                 "Free models can queue for a long time: try again later or another model.") from None
            except urllib.error.HTTPError as error:
                detail = error.read().decode(errors="replace")[:300]
                if not self.fixed_model and models.is_model_unavailable(error.code, detail):
                    models.mark_unavailable(self.model, detail)
                    following = models.candidates(models.FAST)
                    if following and following[0] != self.model:
                        self.model, attempt = following[0], 0
                        continue
                if error.code in (429, 500, 502, 503) and attempt < 3:
                    print(f"[brain] busy ({error.code}), retrying in {5 * attempt} s", flush=True)
                    time.sleep(5 * attempt)
                    continue
                hint = " (Gemini: give the key an API restriction in AI Studio)" if error.code == 403 else ""
                raise SystemExit(f"The model's API refused the request: {error.code} {detail}{hint}") from None
        # keep the history small: old photos are dropped, their text stays
        for message in self.messages[1:-1]:
            if isinstance(message["content"], list):
                message["content"] = [p for p in message["content"] if p["type"] == "text"]
        self.messages.append({"role": "assistant", "content": reply})
        return reply


class FakeBrain:
    """A scripted stand-in (simulator only): finds parts by colour and sorts them like a model
    would, retrying a miss. It tests the tools and the loop, not intelligence."""

    model = "fake-brain"

    def __init__(self, task: dict | None, scene: str) -> None:
        self.scene = scene
        self.colour = next(c for c in ("purple", "red", "green") if c in task["object"]) if task else None
        self.step = 0

    def next_cell(self, text: str, images: list[bytes]) -> str:
        self.step += 1
        if self.scene == "sorting":
            return self._sorting_cell(text)
        if self.step == 1:
            return "Look at the table first.\n```python\nprint(robo.look())\n```"
        if "DONE_CHECK" in text:
            return "The part is in the tray.\n```python\nrobo.done('the part is in the tray')\n```"
        return (f"Pick the {self.colour} part and put it in the tray, retrying a miss.\n```python\n"
                f"for attempt in range(3):\n"
                f"    o, t = robo._fake_find('{self.colour}'), robo._fake_find('blue')\n"
                f"    if o is None or t is None:\n        print('cannot see it'); break\n"
                f"    pick, place = robo.to_table(*o), robo.to_table(*t, height=0)\n"
                f"    robo.show_plan([(pick, place, '{self.colour} part')])\n"
                f"    if robo.pick_at(*pick):\n"
                f"        robo.place_at(*place)\n"
                f"        robo.look()\n"
                f"        print('DONE_CHECK' if robo._fake_find('{self.colour}') else 'gone?')\n"
                f"        break\n"
                f"    print('missed, looking again'); robo.look()\n"
                f"```")


    def _sorting_cell(self, text: str) -> str:
        if self.step == 1:
            return "Rule from the demonstration: plain parts go in the OK area, red-marked parts in the tray.\n```python\nprint(robo.look())\n```"
        if "ALL_SORTED" in text:
            return "Everything is sorted.\n```python\nrobo.done('all parts sorted')\n```"
        return ("Sort every part; ask about any mark I have not seen.\n```python\n"
                "parts, free_ok, free_tray = robo._fake_parts()\n"
                "moves = []\n"
                "for name, xy, mark in parts:\n"
                "    if mark is None:\n        where = free_ok.pop(0)\n"
                "    elif mark == 'red':\n        where = free_tray.pop(0)\n"
                "    else:\n"
                "        answer = robo.known_answer(f'{mark} mark')\n"
                "        if answer:\n"
                "            print(f'remembered from an earlier run ({mark} mark):', answer[:60])\n"
                "        else:\n"
                "            answer = robo.ask_human(f'This part has a {mark} mark I have not seen before: '\n"
                "                                    'should it go in the OK area or in the reject tray?')\n"
                "            print('person said:', answer)\n"
                "        where = free_tray.pop(0) if ('tray' in answer.lower() or 'reject' in answer.lower()) else free_ok.pop(0)\n"
                "    moves.append((xy, where, name))\n"
                "print(robo.show_plan(moves))\n"
                "for xy, where, name in moves:\n"
                "    print(name, 'holding' if robo.pick_at(*xy) else 'missed')\n"
                "    robo.place_at(*where)\n"
                "robo.look()\n"
                "print('ALL_SORTED' if not robo._fake_parts()[0] else 'parts left')\n```")


# -- the job ---------------------------------------------------------------------------
def first_message(record: Path, task: dict | None) -> tuple[str, list[bytes]]:
    """The demonstration, then what the person answered on earlier runs of this skill."""
    text, images = _demonstration(record, task)
    kept = kept_answers(record)
    if kept:
        text += ("\n\nOn earlier runs of this job you asked the person, and they answered. Use these answers: "
                 "don't ask again about a kind of part they already showed you.\n")
        for entry in kept:
            text += f"- You asked: \"{entry['question']}\" They answered: \"{entry['answer']}\""
            if entry.get("image") and (record / entry["image"]).exists():
                images = [*images, (record / entry["image"]).read_bytes()]
                text += f" (image {len(images)}: the part they pointed at)"
            text += "\n"
    return text, images


def _demonstration(record: Path, task: dict | None) -> tuple[str, list[bytes]]:
    """The demonstration as the model sees it: every grab-and-drop the person made (misses
    are never recorded), marked G1/D1, G2/D2... on the before photo, plus the after photo."""
    if (record / "teach.json").exists():  # taught with photos: BEFORE, AFTER, the changes ringed
        teach = json.loads((record / "teach.json").read_text())
        changed = teach.get("changed", [])
        closeups = [(record / f"closeup_{c['label']}.jpg").read_bytes() for c in changed
                    if (record / f"closeup_{c['label']}.jpg").exists()][:MAX_CLOSEUPS]
        text = ("A person showed the job by sorting a few parts with their own hands between two photos. "
                "Image 1: the table BEFORE. Image 2: the table AFTER. Orange rings mark every place that changed, "
                "C1, C2... each labelled 'taken from' (a part was there before) or 'put down' (a part is there after)."
                + (f" Images 3 to {2 + len(closeups)}: close-ups of each ringed place, C1 first, from the photo "
                   "where the part can be seen." if closeups else "") + "\n"
                + "".join(f"- {c['label']}: {c.get('kind', 'changed')}\n" for c in changed))
        if teach.get("said"):
            text += f"While showing, they explained out loud: \"{teach['said'].rstrip('.')}\". Their words are the strongest clue.\n"
        text += ("Work out which part went to which area (NEW PARTS, OK, the reject tray), then the rule behind it: "
                 "what the parts look like, and which area each kind goes to. Say the rule in one sentence, then "
                 "apply it to the table as it is now (it has changed since). Start with robo.look().")
        return text, [(record / "before_marked.jpg").read_bytes(), (record / "after_marked.jpg").read_bytes(), *closeups]
    if not (record / "events.json").exists():  # taught by video: the moves, the rule, the stills
        frames = [f.read_bytes() for f in sorted(record.glob("frame_*.jpg"), key=lambda f: int(f.stem.split("_")[1]))]
        times = task.get("still_times") or []
        heard = f"While working they said: \"{task['heard']}\"\n" if task.get("heard") else ""
        moves = "".join(f"- {m.get('t', '')}: {m.get('part', '')} from {m.get('from', '')} to {m.get('to', '')}\n"
                        for m in task.get("moves", []))
        unclear = (f"Still unclear (ask the person when it matters): {task['unclear']}\n"
                   if task.get("unclear") else "")
        text = (f"A person showed the job in a short video. Attached: {len(frames)} stills from it"
                + (f" (at {', '.join(times)})" if len(times) == len(frames) else "") + ".\n"
                + (f"The moves they made:\n{moves}" if moves else "")
                + f"The rule they showed: {task['rule']}\n{heard}{unclear}"
                "Apply this rule to the table as it is now. Start with robo.look().")
        return text, frames
    record_data = json.loads((record / "events.json").read_text())
    events, said = record_data["events"], record_data.get("said", "")
    marks, pair = [], 0
    for e in events:
        if "pixel_in_before" not in e:
            continue
        pair += e["type"] == "pick"
        marks.append((*e["pixel_in_before"], f"{'G' if e['type'] == 'pick' else 'D'}{pair}"))
    raw = (record / "before.jpg").read_bytes()
    before = _mark(raw, marks)
    after = (record / "after.jpg").read_bytes()
    grabs = [closeup(raw, u, v, label) for u, v, label in marks if label.startswith("G")][:MAX_CLOSEUPS]
    text = (f"A person just showed the job by hand, {pair} grab-and-drop move(s). Image 1: the table BEFORE; "
            f"G1 is where they grabbed first and D1 where they put it down, G2/D2 the second move, and so on. "
            f"Image 2: the table AFTER."
            + (f" Images 3 to {2 + len(grabs)}: close-ups of the grabbed parts, G1 first; in each, the grabbed part "
               "is the one inside the orange ring." if len(grabs) > 1 else
               " Image 3: a close-up; the grabbed part is the one inside the orange ring." if grabs else "") + "\n")
    if said:
        text += f"While showing, they explained out loud: \"{said.rstrip('.')}\". Their words are the strongest clue.\n"
    if task:
        text += f"An earlier reading of the demonstration: {task['task']}.\n"
    text += ("Work out the rule behind what they did, say it in one sentence, then apply it to the table "
             "as it is now (it has changed since). Start with robo.look().")
    return text, [before, after, *grabs]


def fake_final_check(robo: Robo, finished: bool) -> dict:
    """Simulator stand-in for Gemini's final check: reads the simulator's own state."""
    try:
        left = robo._fake_parts()[0]
    except Exception:  # noqa: BLE001 - the blocks scene has no sorting state
        return {"done": bool(finished), "why": "simulator stand-in for Gemini (no Gemini call)"}
    return {"done": not left, "why": "simulator stand-in for Gemini: "
            + ("every part is sorted" if not left else f"{len(left)} part(s) still unsorted")}


class _NoPage:
    """Stands in for the agent page when nobody watches (the test bench)."""
    turns: list = []
    state = photo = photo_n = finished = None

    def __setattr__(self, name, value):
        pass

    def show(self, jpeg: bytes) -> None:
        pass


async def run_job(record: Path, camera_name: str = "sim", fake: bool = False,
                  max_turns: int = MAX_TURNS, ask_human=None, page: bool = True,
                  approve_plans: bool = False, answers=None) -> dict:
    task_file = record / "task.json"
    task = json.loads(task_file.read_text()) if task_file.exists() else None
    scene = "blocks"
    if fake:
        scene = json.load(urllib.request.urlopen("http://127.0.0.1:8800/state", timeout=5)).get("scene", "blocks")
        if scene == "blocks" and task is None:
            raise SystemExit("--fake-brain needs a task.json: run 'understand --fake-gemini' first.")
    brain = FakeBrain(task, scene) if fake else ChatBrain()
    folder = record / f"agent_{datetime.now().strftime('%H%M%S')}"
    folder.mkdir(parents=True)
    print(f"Agent ({brain.model}) on record {record.name}\nRun saved in {folder}", flush=True)
    transcript: list[dict] = []
    finished = False
    page = AgentPage() if page else _NoPage()
    async with Robot.connect("show me once: agent") as robot:
        camera = OverheadCamera.from_name(camera_name, robot.station)
        if answers is None and isinstance(page, AgentPage) and ask_human is None:
            answers = page.answers  # pointing answers arrive where typed ones do
        robo = Robo(robot, camera, asyncio.get_running_loop(), folder, ask_human or page.ask, show=page.show,
                    approve_plans=approve_plans, plan_pause=PLAN_PAUSE_S if isinstance(page, AgentPage) else 0.0,
                    answers=answers)
        text, images = first_message(record, task)
        said = ""
        for name in ("events.json", "teach.json"):  # what the person said while showing, by hand or with photos
            if (record / name).exists():
                said = json.loads((record / name).read_text()).get("said", "")
        taught_with = "photos" if (record / "teach.json").exists() else "hand"
        job = ((task or {}).get("rule") or (task or {}).get("task")
               or (f'shown with {taught_with}: "{said}"' if said else f"shown once with {taught_with}, rule worked out from it"))
        page.robo, page.job, page.started, page.table = robo, job, time.monotonic(), robot.table
        if camera_name == "sim":  # the photos show the arm parked: let people watch it move
            page.live = "http://127.0.0.1:8800/frame/front.jpg"
        errors: list[str] = []
        started = time.monotonic()
        for turn in range(1, max_turns + 1):
            page.state = f"step {turn}: thinking..."
            reply = await asyncio.to_thread(brain.next_cell, text, images)
            code = extract_code(reply)
            thought = reply.split("```")[0].strip()
            print(f"\n--- turn {turn} --- {thought}", flush=True)
            if code is None:
                text, images = "Reply with exactly one ```python``` block.", []
                transcript.append({"turn": turn, "reply": reply, "output": "(no code)"})
                continue
            print(code.rstrip(), flush=True)
            page.state = f"step {turn}: running the code"
            photos_before = robo.photos_taken
            output, finished = await asyncio.to_thread(run_cell, code, robo, fake)
            print(f">>> {output}", flush=True)
            transcript.append({"turn": turn, "thought": thought, "code": code, "output": output})
            page.turns.append(transcript[-1])
            (folder / "transcript.json").write_text(json.dumps(transcript, indent=2))
            if finished:
                print(f"\nDone: {robo.summary}")
                page.state, page.finished = f"Done: {robo.summary}", True
                break
            text = f"Output:\n{output}"
            errors.append(output if "ERROR" in output or "REFUSED" in output else "")
            if len(errors) >= STUCK_TURNS and errors[-1] and len(set(errors[-STUCK_TURNS:])) == 1:
                text += ("\nYou have hit the same error " f"{STUCK_TURNS}" " times in a row: you seem stuck. "
                         "Change approach, ask the person with robo.ask_human, or stop with "
                         "robo.done('could not finish: <why>').")
            images = []
            if robo.photos_taken > photos_before:
                text += f"\nNewest photo (photo {robo.photos_taken}) attached."
                images = [robo.photo]
            if robo.extra_images:
                text += "\nAlso attached: a close-up of the part the person pointed at."
                images, robo.extra_images = [*images, *robo.extra_images], []
        else:
            print(f"\nStopped after {max_turns} turns without robo.done().")
            page.state, page.finished = f"Stopped after {max_turns} steps", True
        await robot.park()
        final = await camera.jpeg()  # the table as it is now, for the second opinion
        (folder / "final.jpg").write_bytes(final)
        seconds = round(time.monotonic() - started)
        verdict = fake_final_check(robo, finished) if fake else await final_check(job or robo.summary or "", final)
    print(f"Gemini's own check of the final photo: {verdict.get('done')} ({verdict.get('why', '')})", flush=True)
    (folder / "actions.txt").write_text("\n".join(robo.log) + "\n")
    summary = {"finished": finished, "summary": robo.summary, "turns": len(transcript), "model": brain.model,
               "seconds": seconds, **robo.stats, "gemini_check": verdict,
               "checks": agreement(verdict, finished)}
    (folder / "summary.json").write_text(json.dumps(summary, indent=2))
    report = build_report(folder, robo.log, summary, robot.table, job)
    page.report = report.read_bytes()
    print(f"Shift report: {report}", flush=True)
    if isinstance(page, AgentPage):  # leave the page up so people can read the result and the report
        import sys
        print(f"The agent page stays open at http://127.0.0.1:{PAGE_PORT}/agent: press Ctrl+C to quit.", flush=True)
        await asyncio.sleep(24 * 3600 if sys.stdin and sys.stdin.isatty() else 30)
    return summary
