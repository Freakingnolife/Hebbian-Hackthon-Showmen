"""Gemini's part of Show me once.

understand: from the Show record (before photo with the pick and drop spots marked,
            and the after photo), Gemini writes the task as one sentence, plus what to
            pick and where it goes. Saved as task.json in the record folder.
repeat:     Gemini looks at a fresh overhead photo, points at the object and the target;
            our code turns the points into table positions and RUA picks and drops.
            Gemini then checks the result in a new photo, and we retry up to 3 times.

Set GEMINI_API_KEY in a .env file in this folder (it is never committed). Which Gemini 4 model
does which step is set in showme/models.py: fast steps use gemini-4-hydrogen, working out the
job uses gemini-4-carbon, both overridable in .env. --fake-gemini answers from colours in the
image instead (simulator only), so the whole loop can be tested without a key.
"""

import io
import json
import os
import time
from pathlib import Path

import numpy as np
from hebbian_rua.client.environment import load_environment
from PIL import Image, ImageDraw, ImageFont

from showme import models
from showme.camera import OverheadCamera
from showme.refine import refine
from showme.skills import Robot, SkillError
from showme.table import TableMap, in_safe_box

ATTEMPTS = 3


# -- talking to Gemini ------------------------------------------------------------
def _client():
    from google import genai

    load_environment()
    if not os.environ.get("GEMINI_API_KEY"):
        raise SystemExit("No GEMINI_API_KEY. Put GEMINI_API_KEY=... in a .env file in the rua-practice folder.")
    return genai.Client()


def _json_config():
    """JSON answers. GEMINI_THINKING in .env (minimal, low, medium, high) sets how long Gemini
    thinks first; unset keeps the model's default (high for Gemini 4). Google's own robotics
    skills use low for finding objects, high in clutter: try low if each step feels slow."""
    from google.genai import types
    level = os.environ.get("GEMINI_THINKING", "").strip().upper()
    thinking = types.ThinkingConfig(thinking_level=level) if level else None
    return types.GenerateContentConfig(response_mime_type="application/json", temperature=0.0,
                                       thinking_config=thinking)


def _skip_model(error, model: str, tried: list[str]) -> bool:
    """After an API error: True to try the next model (the key can't use this one)."""
    if not models.is_model_unavailable(error.code, str(error.message)):
        return False
    if model != tried[-1]:
        models.mark_unavailable(model, str(error.message))
        return True
    raise SystemExit(f"Gemini refused {model}: {error.message}\nTurn on billing for the key in AI Studio, "
                     "or use the event's credits.") from None


def _call(role: str, generate, what: str):
    """Run generate(model) with the role's model; if the key can't use that model, fall back
    (showme/models.py). Any other error is raised as it is."""
    from google.genai import errors

    tried = models.candidates(role)
    for model in tried:
        started = time.monotonic()
        try:
            response = generate(model)
        except errors.APIError as error:
            if _skip_model(error, model, tried):
                continue
            raise
        print(f"[gemini] {model} {what} in {time.monotonic() - started:.1f}s", flush=True)
        return response
    raise SystemExit("No Gemini model available to this key.")


async def ask(prompt: str, images: list[bytes], role: str = models.FAST) -> dict:
    """One Gemini call with images; the answer must be JSON. role: models.FAST or models.DEEP."""
    from google.genai import errors, types

    client = _client()
    parts = [types.Part.from_bytes(data=jpeg, mime_type="image/jpeg") for jpeg in images]
    tried = models.candidates(role)
    for model in tried:
        started = time.monotonic()
        try:
            response = await client.aio.models.generate_content(
                model=model, contents=[*parts, prompt], config=_json_config())
        except errors.APIError as error:
            if _skip_model(error, model, tried):
                continue
            raise
        print(f"[gemini] {model} answered in {time.monotonic() - started:.1f}s", flush=True)
        return json.loads(response.text)
    raise SystemExit("No Gemini model available to this key.")


UNDERSTAND_PROMPT = """You are watching a person teach a robot arm by demonstration.
Image 1 is an overhead photo of the table BEFORE. Circle 1 marks where the robot's gripper
grabbed something; circle 2 marks where it let go. Image 2 is the same table AFTER.
{closeup}Work out the task so it can be repeated even if objects are moved around later.{said}
Answer only JSON:
{{"task": "<one short instruction, like 'Put the purple block in the blue tray'>",
 "object": "<short visual description of the object that was moved>",
 "target": "<short visual description of where it was put (an object or a place)>"}}"""

CLOSEUP_LINES = """Image 3 is a close-up from image 1: the grabbed part is the one inside the orange ring. Look at its
colour, shape and any coloured mark, so the robot can find parts like it later.
"""

POINT_PROMPT = """Overhead photo of a robot work table. Ignore the robot arm, the printed paper mat
and its black square markers, lines and text. Find:
- object: {object}
- target: {target}
Point at the centre of the TOP of the object, and at the centre of the target.
Points are [y, x], each from 0 to 1000 across the image (0,0 is the top-left).
If one is not visible, use null. Answer only JSON: {{"object": [y, x] or null, "target": [y, x] or null}}"""

CHECK_PROMPT = """Overhead photo of a robot work table. The task was: {task}
Is it done now? Answer only JSON: {{"done": true or false, "why": "<a few words>"}}"""


# -- fake Gemini for the simulator: colour blobs instead of a model ----------------
# Hue ranges on PIL's 0-255 HSV scale. Hue (not raw RGB) keeps purple apart from the
# blue tray walls, which RGB thresholds mixed up.
COLOURS = {
    "red": [(0, 12), (245, 256)],
    "green": [(70, 110)],
    "blue": [(140, 172)],
    "purple": [(180, 203)],
}


def _mask(rgb: np.ndarray, colour: str) -> np.ndarray:
    hsv = np.array(Image.fromarray(rgb.astype(np.uint8)).convert("HSV")).astype(int)
    h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    hue = np.zeros(h.shape, bool)
    for lo, hi in COLOURS[colour]:
        hue |= (h >= lo) & (h < hi)
    return hue & (s > 100) & (v > 60)


def _blob(rgb: np.ndarray, colour: str) -> tuple[float, float] | None:
    """Centre of the main patch of this colour: median, then mean of pixels near it,
    so a few stray pixels elsewhere in the photo don't drag the point off the object."""
    ys, xs = np.nonzero(_mask(rgb, colour))
    if len(xs) < 30:
        return None
    my, mx = np.median(ys), np.median(xs)
    near = np.hypot(ys - my, xs - mx) < 40
    return float(ys[near].mean()), float(xs[near].mean())


def _colour_word(text: str) -> str:
    for word in COLOURS:
        if word in text.lower():
            return word
    raise ValueError(f"fake Gemini only knows colours {list(COLOURS)}; got '{text}'")


def last_demo(events: list[dict]) -> list[dict]:
    """The demonstration to learn from: the last grab and the drop after it.

    People retry while showing; the last complete grab-and-drop is the one they meant.
    (Missed grabs are never recorded: see the grip check in skills.pick_at.)"""
    picks = [i for i, e in enumerate(events) if e["type"] == "pick"]
    if not picks:
        raise SystemExit("The Show record has no grab in it. Run mirror again and grab something.")
    i = picks[-1]
    drops = [e for e in events[i + 1:] if e["type"] == "drop"]
    return [events[i], *drops[:1]]


def fake_understand(before: bytes, events: list[dict]) -> dict:
    rgb = np.array(Image.open(io.BytesIO(before)).convert("RGB"))
    u, v = events[0]["pixel_in_before"]
    patch = rgb[max(0, v - 25):v + 25, max(0, u - 25):u + 25]
    counts = {c: int(_mask(patch, c).sum()) for c in ("red", "green", "purple")}
    colour = max(counts, key=counts.get)
    return {"task": f"Put the {colour} block in the blue tray", "object": f"the {colour} block",
            "target": "the blue tray"}


def fake_point(rgb: np.ndarray, task: dict) -> dict:
    h, w = rgb.shape[:2]

    def norm(p):
        return None if p is None else [p[0] / h * 1000, p[1] / w * 1000]

    return {"object": norm(_blob(rgb, _colour_word(task["object"]))),
            "target": norm(_blob(rgb, _colour_word(task["target"])))}


def fake_check(rgb: np.ndarray, task: dict) -> dict:
    obj = _blob(rgb, _colour_word(task["object"]))
    ys, xs = np.nonzero(_mask(rgb, _colour_word(task["target"])))
    done = (obj is not None and len(xs) > 30
            and ys.min() < obj[0] < ys.max() and xs.min() < obj[1] < xs.max())
    return {"done": bool(done), "why": "object is inside the target" if done else "object is not in the target"}


# -- drawing marks on photos (for Gemini, and for the team to see what happened) ---
def _mark(jpeg: bytes, points: list[tuple[float, float, str]]) -> bytes:
    img = Image.open(io.BytesIO(jpeg)).convert("RGB")
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=22)
    for u, v, label in points:
        draw.ellipse([u - 16, v - 16, u + 16, v + 16], outline=(255, 140, 0), width=4)
        draw.text((u + 20, v - 14), label, fill=(255, 140, 0), font=font, stroke_width=2, stroke_fill=(0, 0, 0))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=90)
    return buf.getvalue()


CLOSEUP_SIDE = 0.13   # close-up crop size, as a share of the photo width (about two parts wide)
CLOSEUP_WIDTH = 384


def closeup(jpeg: bytes, u: float, v: float, label: str = "") -> bytes:
    """A close-up around one pixel of a photo, enlarged, with an orange ring around that spot
    (so a neighbouring part in the crop is not mistaken for the grabbed one)."""
    img = Image.open(io.BytesIO(jpeg)).convert("RGB")
    half = img.width * CLOSEUP_SIDE / 2
    box = (max(0, round(u - half)), max(0, round(v - half)),
           min(img.width, round(u + half)), min(img.height, round(v + half)))
    crop = img.crop(box)
    scale = CLOSEUP_WIDTH / max(1, crop.width)
    crop = crop.resize((CLOSEUP_WIDTH, max(1, round(crop.height * scale))))
    draw = ImageDraw.Draw(crop)
    cu, cv, r = (u - box[0]) * scale, (v - box[1]) * scale, CLOSEUP_WIDTH * 0.24
    draw.ellipse([cu - r, cv - r, cu + r, cv + r], outline=(255, 140, 0), width=4)
    if label:
        draw.text((8, 6), label, fill=(255, 140, 0), font=ImageFont.load_default(size=26),
                  stroke_width=2, stroke_fill=(0, 0, 0))
    buf = io.BytesIO()
    crop.save(buf, "JPEG", quality=92)
    return buf.getvalue()


# -- the two steps -------------------------------------------------------------------
async def understand(record: Path, camera_name: str = "sim", fake: bool = False) -> dict:
    before, after = (record / "before.jpg").read_bytes(), (record / "after.jpg").read_bytes()
    record_data = json.loads((record / "events.json").read_text())
    events = last_demo(record_data["events"])
    said = record_data.get("said", "")
    marks = [(*e["pixel_in_before"], str(i + 1)) for i, e in enumerate(events) if "pixel_in_before" in e]
    marked = _mark(before, marks)
    (record / "before_marked.jpg").write_bytes(marked)
    explained = (f'\nWhile showing, the person explained out loud: "{said}". Their words are the strongest '
                 "clue to the rule: use them.") if said else ""
    images = [marked, after]
    if "pixel_in_before" in events[0]:
        images.append(closeup(before, *events[0]["pixel_in_before"]))
        (record / "grabbed_closeup.jpg").write_bytes(images[-1])
    prompt = UNDERSTAND_PROMPT.format(said=explained, closeup=CLOSEUP_LINES if len(images) == 3 else "")
    task = fake_understand(before, events) if fake else await ask(prompt, images, models.DEEP)
    if said:
        task["said"] = said
    (record / "task.json").write_text(json.dumps(task, indent=2))
    print(f"Task: {task['task']}\n  pick:  {task['object']}\n  place: {task['target']}"
          + (f"\n  heard: {said}" if said else ""))
    return task


async def repeat(record: Path, camera_name: str = "sim", fake: bool = False) -> bool:
    task = json.loads((record / "task.json").read_text())
    print(f"Repeating: {task['task']}")
    async with Robot.connect("show me once: repeat") as robot:
        camera = OverheadCamera.from_name(camera_name, robot.station)
        for attempt in range(1, ATTEMPTS + 1):
            await robot.park()
            jpeg = await camera.jpeg()
            rgb = np.array(Image.open(io.BytesIO(jpeg)).convert("RGB"))
            tm = TableMap.from_image(rgb, robot.table)
            points = fake_point(rgb, task) if fake else await ask(POINT_PROMPT.format(**task), [jpeg])
            if not points.get("object") or not points.get("target"):
                print(f"attempt {attempt}: Gemini can't see {'the object' if not points.get('object') else 'the target'}")
                continue
            ox, oy = tm.point_to_table(points["object"], robot.table["block_height"])
            ox, oy, _ = refine(rgb, tm, ox, oy, robot.table["block_height"])
            tx, ty = tm.point_to_table(points["target"], 0.0)
            h, w = rgb.shape[:2]
            (record / f"repeat_{attempt}.jpg").write_bytes(_mark(jpeg, [
                (points["object"][1] / 1000 * w, points["object"][0] / 1000 * h, "pick"),
                (points["target"][1] / 1000 * w, points["target"][0] / 1000 * h, "place")]))
            print(f"attempt {attempt}: pick at ({ox:.3f}, {oy:.3f}), place at ({tx:.3f}, {ty:.3f})")
            if not (in_safe_box(ox, oy, robot.table) and in_safe_box(tx, ty, robot.table)):
                print("  outside the safe box: move the object or the target back onto the work area")
                return False
            try:
                await robot.pick_at(ox, oy)
                await robot.drop_at(tx, ty)
            except SkillError as error:
                print(f"  move failed: {error}")
                continue
            await robot.park()
            check_jpeg = await camera.jpeg()
            check_rgb = np.array(Image.open(io.BytesIO(check_jpeg)).convert("RGB"))
            verdict = fake_check(check_rgb, task) if fake else await ask(CHECK_PROMPT.format(**task), [check_jpeg])
            (record / f"result_{attempt}.jpg").write_bytes(check_jpeg)
            print(f"  done: {verdict.get('done')} ({verdict.get('why', '')})")
            if verdict.get("done"):
                return True
    print("Gave up after 3 attempts")
    return False


# -- teaching by video ------------------------------------------------------------------
# How Gemini watches: VIDEO_FPS frames a second (the default is 1, which skips most of a quick
# grab), agentic video processing where the model supports it, high media resolution, plus sharp
# stills from the moments the hand paused (showme/keyframes.py). The prompt asks for the moves
# first, with times, then the rule, then a check that the rule explains every move: the order
# stops it guessing a rule before it has looked.
VIDEO_FPS = 5.0
VIDEO_FRAME_BUDGET = 300      # frames per clip; longer clips get a lower fps

VIDEO_PROMPT = """The video shows a person doing a job at a robot work table with their own hands,
for example sorting parts. After the video come sharp stills from the moments their hand paused
(usually a grab or a put-down), each with its time.
Listen too: if the person explains out loud ("red marks are rejects"), their words are the
strongest clue to the rule.

Work in this order:
1. MOVES: list every move they made, in order, with the time (M:SS). Each move is one grab and
   one put-down. Describe the part closely enough to tell it apart from the others (colour,
   shape, coloured marks) and say where it came from and where it went.
2. RULE: the rule behind the moves, so a robot can apply it to new parts later even when things
   are in different places: which parts go where, and how to tell them apart.
3. CHECK: go through your moves one by one: does your rule send that part where the person put
   it? If any move does not fit, fix the rule, or say what is unclear.

Answer only JSON:
{"moves": [{"t": "M:SS", "part": "<the part>", "from": "<where it was>", "to": "<where it went>"}],
 "rule": "<the rule in one or two sentences>",
 "task": "<one short instruction>",
 "heard": "<what the person said that matters, or empty>",
 "object": "<what gets moved>", "target": "<where things go>",
 "fits_all_moves": true or false,
 "unclear": "<anything the robot should ask a person about, or empty>"}"""

REVISE_PROMPT = """A person showed a robot a sorting job. These are the moves they made:
{moves}
{heard}A first reading gave this rule: "{rule}", but it does not explain every move ({unclear}).
Write the simplest rule that sends EVERY part above where the person put it. If no simple rule
fits, keep the best one and say what a person should be asked.
Answer only JSON: {{"rule": "<rule>", "task": "<one short instruction>", "fits_all_moves": true or false,
"unclear": "<what to ask, or empty>"}}"""


def _video_part(uploaded, fps: float, agentic: bool):
    from google.genai import types

    return types.Part(file_data=types.FileData(file_uri=uploaded.uri, mime_type=uploaded.mime_type),
                      video_metadata=types.VideoMetadata(fps=fps),
                      media_processing=types.MediaProcessing.AGENTIC if agentic else None)


def video_contents(uploaded, picked: list[tuple[float, bytes]], fps: float, agentic: bool) -> list:
    """What Gemini gets: the video, the stills with their times, and the prompt last."""
    from google.genai import types

    from showme.keyframes import mmss
    contents = [_video_part(uploaded, fps, agentic)]
    for t, jpeg in picked:
        contents += [f"Still at {mmss(t)}:", types.Part.from_bytes(data=jpeg, mime_type="image/jpeg")]
    return [*contents, VIDEO_PROMPT]


def _video_config():
    from google.genai import types

    return types.GenerateContentConfig(response_mime_type="application/json", temperature=0.0,
                                       media_resolution=types.MediaResolution.MEDIA_RESOLUTION_HIGH)


def _watch(client, uploaded, picked, fps: float) -> dict:
    """One watch of the video. Tries agentic video processing first; if the API turns that
    down for this model, watches again the standard way."""
    from google.genai import errors

    agentic = [True]

    def generate(model):
        try:
            return client.models.generate_content(model=model, config=_video_config(),
                                                  contents=video_contents(uploaded, picked, fps, agentic[0]))
        except errors.APIError as error:
            if not agentic[0] or error.code != 400 or models.is_model_unavailable(error.code, str(error.message)):
                raise
            print(f"[gemini] {model} would not do agentic video ({str(error.message)[:80]}); watching normally",
                  flush=True)
            agentic[0] = False
            return client.models.generate_content(model=model, config=_video_config(),
                                                  contents=video_contents(uploaded, picked, fps, False))

    return json.loads(_call(models.DEEP, generate, "watched the video").text)


def check_rule(client, task: dict) -> dict:
    """If Gemini's own check says the rule doesn't explain every move, ask once more with the
    move list alone, and keep the better rule."""
    if task.get("fits_all_moves", True) or not task.get("moves"):
        return task
    moves = "\n".join(f"- {m.get('t', '')}: {m.get('part', '')} from {m.get('from', '')} to {m.get('to', '')}"
                       for m in task["moves"])
    heard = f'While working they said: "{task["heard"]}"\n' if task.get("heard") else ""
    prompt = REVISE_PROMPT.format(moves=moves, heard=heard, rule=task.get("rule", ""),
                                  unclear=task.get("unclear") or "some moves don't fit")
    revised = json.loads(_call(models.DEEP, lambda model: client.models.generate_content(
        model=model, contents=[prompt], config=_json_config()), "rechecked the rule").text)
    print(f"Rule rechecked against every move: {revised.get('rule')}", flush=True)
    return {**task, **{k: revised[k] for k in ("rule", "task", "fits_all_moves", "unclear") if k in revised},
            "first_rule": task.get("rule", "")}


def understand_video(video: Path, records: Path) -> Path:
    """Gemini watches a phone clip of the job and writes the rule. Makes a new record folder
    the agent can use (task.json with the moves and the rule, plus the stills)."""
    from showme import keyframes

    client = _client()
    seconds = keyframes.clip_seconds(video)
    if seconds > 90:
        print(f"The clip is {seconds:.0f} s long; under a minute works best.", flush=True)
    fps = min(VIDEO_FPS, VIDEO_FRAME_BUDGET / seconds) if seconds else VIDEO_FPS
    picked = keyframes.stills(video)
    print(f"Uploading {video.name} to Gemini ({seconds:.0f} s, watched at {fps:.1f} frames a second, "
          f"{len(picked)} stills)...", flush=True)
    uploaded = client.files.upload(file=str(video))
    while uploaded.state and uploaded.state.name == "PROCESSING":
        time.sleep(2)
        uploaded = client.files.get(name=uploaded.name)
    if uploaded.state and uploaded.state.name == "FAILED":
        raise SystemExit("Gemini could not process the video. Try a shorter clip (under a minute), MP4.")
    task = check_rule(client, _watch(client, uploaded, picked, fps))
    return save_video_task(task, picked, video, records)


def save_video_task(task: dict, picked: list[tuple[float, bytes]], video: Path, records: Path) -> Path:
    from showme.keyframes import mmss

    folder = records / f"video-{time.strftime('%H%M%S')}"
    folder.mkdir(parents=True)
    task["source_video"] = video.name
    task["still_times"] = [mmss(t) for t, _ in picked]
    (folder / "task.json").write_text(json.dumps(task, indent=2))
    for i, (_, jpeg) in enumerate(picked, start=1):  # the agent sees these too
        (folder / f"frame_{i}.jpg").write_bytes(jpeg)
    (records / "latest.txt").write_text(folder.name)
    for m in task.get("moves", []):
        print(f"  {m.get('t', '')}  {m.get('part', '')}: {m.get('from', '')} -> {m.get('to', '')}")
    heard = f"\nHeard: {task['heard']}" if task.get("heard") else ""
    fits = "" if task.get("fits_all_moves", True) else "\nThe rule does not explain every move."
    unclear = f"\nUnclear, the robot will ask: {task['unclear']}" if task.get("unclear") else ""
    print(f"Task: {task['task']}\nRule: {task['rule']}{heard}{fits}{unclear}\n"
          f"Saved as records/{folder.name}; now run the agent.")
    return folder
