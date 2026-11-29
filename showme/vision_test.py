"""Vision test: how well does Gemini find real objects on the real mat? No arm needed.

Put the printed mat under the overhead camera and a few objects on it (a box, a short bottle,
a small toy), then:

    uv run python show_me_once.py vision-test --camera usb:1            # a USB webcam, no RUA station
    uv run python show_me_once.py vision-test --camera usb:1 --runs 3   # 3 photos: is it consistent?
    uv run python show_me_once.py vision-test --camera usb:1 --practice-mat   # on the A4 practice mat

No A3 printer? Print mat_A4_practice.pdf on A4 at 100% and add --practice-mat: same markers,
an OK square and a practice area, laid out in table_a4_practice.json. It tests the camera and
Gemini only; positions are then on the page, not where the arm would be.

Gemini lists every object it sees; we turn each into a table position with the mat markers,
and say whether the arm could reach it and grip it. Put one object exactly in the middle of
the printed OK square and the test also measures how far off the position is, in millimetres.
Everything is saved in records/vision-<time>/: the photos, the marked photos and report.txt.

In the simulator (./start.sh sorting), --fake-gemini answers from the simulator's own state,
which checks the geometry without a Gemini key.
"""

import io
import json
import math
import urllib.request
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from showme.camera import OverheadCamera
from showme.refine import refine
from showme.table import TableMap, in_safe_box, load_table

HERE = Path(__file__).resolve().parent.parent
RECORDS = HERE / "records"
PRACTICE_TABLE = HERE / "table_a4_practice.json"

# Rough limits until per-object sizes are tuned on the real arm.
MAX_GRIP_WIDTH_M = 0.045   # the jaws must close across the object's narrow side
MAX_HEIGHT_M = 0.05        # the arm hovers at most ~6 cm above the table pointing down
MAX_GUESS_HEIGHT_M = 0.15  # a height guess above this is treated as a mistake
SAME_OBJECT_M = 0.03       # across runs, positions closer than this are the same object
OK_MATCH_M = 0.03          # an object this close to the OK square's centre is "on it"
GOOD_MM, FAIR_MM = 5, 10   # position error: under 5 mm good, under 10 mm workable

DETECT_PROMPT = """Overhead photo of a robot work table, taken straight down.
Ignore the robot arm, people's hands, and the printed paper mat with its black square markers,
lines, outlines and text. List every OTHER object lying on the mat.
For each object give:
- "name": a short visual description, like "red cube" or "small green bottle"
- "box": [ymin, xmin, ymax, xmax] around the object, each 0-1000 across the image
- "top": [y, x], the centre of the object's top face, each 0-1000
- "height_cm": your best guess of how tall it stands, in centimetres
Answer only JSON: {"objects": [{"name": ..., "box": [...], "top": [...], "height_cm": ...}]}"""


def _fake_objects(tm: TableMap, table: dict) -> dict:
    """Simulator only: what a perfect detector would say, from the simulator's state."""
    state = json.load(urllib.request.urlopen("http://127.0.0.1:8800/state", timeout=5))
    h = table["block_height"]

    def seen(x, y):  # where the top of a part at (x, y) appears, as Gemini's [y, x] on 0-1000
        u, v = tm.table_to_pixel_at(x, y, h)
        return [v / tm.height * 1000, u / tm.width * 1000]

    objects = []
    for name, block in state["blocks"].items():
        x, y = block["xy"]
        if not block.get("on_table", True) or not (table["mat"]["paper_x"][0] < x < table["mat"]["paper_x"][1]):
            continue
        corners = [seen(x + dx, y + dy) for dx in (-h / 2, h / 2) for dy in (-h / 2, h / 2)]
        ys, xs = [c[0] for c in corners], [c[1] for c in corners]
        objects.append({"name": name, "box": [min(ys), min(xs), max(ys), max(xs)],
                        "top": seen(x, y), "height_cm": h * 100, "truth": [x, y]})
    return {"objects": objects}


def _measure(obj: dict, tm: TableMap, table: dict, rgb: np.ndarray) -> dict:
    """Gemini's answer for one object -> table position, size and what the arm can do."""
    guess = obj.get("height_cm")
    height = min(max(float(guess), 0.0) / 100, MAX_GUESS_HEIGHT_M) if isinstance(guess, (int, float)) else load_table()["block_height"]
    x, y = tm.point_to_table(obj["top"], height)
    fx, fy, refined = refine(rgb, tm, x, y, height)
    ymin, xmin, ymax, xmax = obj["box"]
    corners = [tm.point_to_table([py, px], height) for py in (ymin, ymax) for px in (xmin, xmax)]
    size = sorted([max(c[0] for c in corners) - min(c[0] for c in corners),
                   max(c[1] for c in corners) - min(c[1] for c in corners)])
    return {"name": str(obj.get("name", "object")), "x": x, "y": y, "fx": fx, "fy": fy, "refined": refined,
            "height": height,
            "narrow": size[0], "long": size[1],
            "reachable": in_safe_box(x, y, table), "grippable": size[0] <= MAX_GRIP_WIDTH_M and height <= MAX_HEIGHT_M,
            "box": obj["box"], "top": obj["top"], "truth": obj.get("truth")}


def _draw(jpeg: bytes, found: list[dict], ok_px: tuple[float, float]) -> bytes:
    img = Image.open(io.BytesIO(jpeg)).convert("RGB")
    w, h = img.size
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=max(16, w // 70))
    u, v = ok_px
    draw.line([u - 12, v, u + 12, v], fill=(0, 200, 255), width=3)
    draw.line([u, v - 12, u, v + 12], fill=(0, 200, 255), width=3)
    for i, f in enumerate(found, 1):
        ymin, xmin, ymax, xmax = f["box"]
        colour = (0, 200, 80) if f["reachable"] and f["grippable"] else (255, 140, 0)
        draw.rectangle([xmin / 1000 * w, ymin / 1000 * h, xmax / 1000 * w, ymax / 1000 * h], outline=colour, width=3)
        px, py = f["top"][1] / 1000 * w, f["top"][0] / 1000 * h
        draw.ellipse([px - 6, py - 6, px + 6, py + 6], fill=colour)
        draw.text((xmax / 1000 * w + 6, ymin / 1000 * h), f"{i} {f['name']}", fill=colour, font=font,
                  stroke_width=2, stroke_fill=(0, 0, 0))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=90)
    return buf.getvalue()


def _line(i: int, f: dict, practice: bool) -> str:
    can = []
    if not f["reachable"]:
        can.append("OUTSIDE THE PRACTICE AREA" if practice else "OUT OF REACH: move it into the work zone")
    if f["narrow"] > MAX_GRIP_WIDTH_M:
        can.append(f"TOO WIDE for the jaws (over {MAX_GRIP_WIDTH_M * 100:.1f} cm)")
    if f["height"] > MAX_HEIGHT_M:
        can.append(f"TOO TALL for the arm (over {MAX_HEIGHT_M * 100:.0f} cm)")
    verdict = ("The gripper could hold it" if practice else "The arm can reach and grip it") if not can else "; ".join(can)
    where = "on the page" if practice else "from the arm's base"
    text = (f"{i}. {f['name']}: at x {f['x'] * 100:.1f} cm, y {f['y'] * 100:+.1f} cm {where}; about "
            f"{f['narrow'] * 100:.1f} x {f['long'] * 100:.1f} cm, {f['height'] * 100:.1f} cm tall (Gemini's guess). "
            f"{verdict}")
    if f["truth"]:
        text += f". Off by {math.dist((f['x'], f['y']), f['truth']) * 1000:.1f} mm from the simulator's truth"
    return text


def _grade(mm: float) -> str:
    return "good" if mm < GOOD_MM else "workable" if mm < FAIR_MM else "too far off: tell Claude"


async def vision_test(camera_name: str, runs: int = 1, fake: bool = False, practice: bool = False) -> Path:
    from showme import gemini

    if fake and (camera_name != "sim" or practice):
        raise SystemExit("--fake-gemini only works with the simulator's camera and its A3 mat (--camera sim)")
    if camera_name != "sim" and not camera_name.startswith("usb:"):
        raise SystemExit("vision-test reads the camera directly: use --camera usb:1 (or usb:0, usb:2) or --camera sim")
    table = load_table(PRACTICE_TABLE) if practice else load_table()
    camera = OverheadCamera.from_name(camera_name)
    folder = RECORDS / f"vision-{datetime.now().strftime('%H%M%S')}"
    mat_name = "A4 practice mat" if practice else "A3 mat"
    report: list[str] = [f"Vision test, camera {camera_name}, {runs} photo(s), {mat_name}"]
    all_runs: list[list[dict]] = []
    try:
        for run in range(1, runs + 1):
            jpeg = await camera.jpeg()
            folder.mkdir(parents=True, exist_ok=True)
            (folder / f"photo_{run}.jpg").write_bytes(jpeg)
            rgb = np.array(Image.open(io.BytesIO(jpeg)).convert("RGB"))
            try:
                tm = TableMap.from_image(rgb, table)
            except ValueError as error:
                raise SystemExit(f"{error} Photo saved: {folder.relative_to(RECORDS.parent)}/photo_{run}.jpg")
            answer = _fake_objects(tm, table) if fake else await gemini.ask(DETECT_PROMPT, [jpeg])
            found = [_measure(o, tm, table, rgb) for o in answer.get("objects", []) if o.get("top") and o.get("box")]
            ok_px = tm.table_to_pixel(*table["ok_zone"]["xy"])
            (folder / f"marked_{run}.jpg").write_bytes(_draw(jpeg, found, ok_px))
            report.append(f"\nPhoto {run}: Gemini found {len(found)} object(s)")
            report += [_line(i, f, practice) for i, f in enumerate(found, 1)]
            all_runs.append(found)
    finally:
        camera.close()

    ok = table["ok_zone"]["xy"]
    on_ok = [min(found, key=lambda f: math.dist((f["x"], f["y"]), ok)) for found in all_runs if found]
    on_ok = [f for f in on_ok if math.dist((f["x"], f["y"]), ok) < OK_MATCH_M]
    if on_ok:
        worst = max(math.dist((f["x"], f["y"]), ok) * 1000 for f in on_ok)
        refined = max(math.dist((f["fx"], f["fy"]), ok) * 1000 for f in on_ok)
        report.append(f"\nAccuracy: the object on the OK square is {worst:.1f} mm from the square's centre "
                      f"at worst by Gemini's point ({_grade(worst)}), {refined:.1f} mm after the OpenCV centre "
                      f"step ({_grade(refined)}; {on_ok[-1]['refined']}).")
    else:
        report.append("\nAccuracy: no object on the OK square. Put one exactly in its middle to measure this.")
    if runs > 1 and all_runs[0]:
        spreads = []
        for first in all_runs[0]:
            seen = [first] + [min(r, key=lambda f: math.dist((f["x"], f["y"]), (first["x"], first["y"])))
                              for r in all_runs[1:] if r]
            seen = [f for f in seen if math.dist((f["x"], f["y"]), (first["x"], first["y"])) < SAME_OBJECT_M]
            mx, my = np.mean([f["x"] for f in seen]), np.mean([f["y"] for f in seen])
            spreads.append((first["name"], len(seen), max(math.dist((f["x"], f["y"]), (mx, my)) for f in seen) * 1000))
        report.append("Consistency across photos (how far each object's position wandered):")
        report += [f"  {name}: found in {n} of {runs} photos, wandered {mm:.1f} mm ({_grade(mm)})"
                   for name, n, mm in spreads]
    report.append(f"\nSaved in {folder.relative_to(RECORDS.parent)}/: green boxes = "
                  f"{'the gripper could hold it' if practice else 'the arm can reach and grip it'}, "
                  "orange = it can't; the blue cross is the OK square's centre.")
    text = "\n".join(report)
    (folder / "report.txt").write_text(text + "\n")
    (folder / "objects.json").write_text(json.dumps(all_runs, indent=2))
    print(text)
    return folder
