"""Teach with photos: a person sorts a few parts with their own hands between two photos.

    uv run python show_me_once.py teach-photos --camera usb:1      (./go.sh: menu t)

The overhead camera watches the mat (showme/watch.py). BEFORE is the last still picture before
anything moves; AFTER is taken once the mat has been still for 2 s again. With --manual, press
Enter for each instead. The pair is shown to confirm, then saved as a record the agent learns
from: before.jpg, after.jpg (the places that changed ringed and numbered), close-ups of the parts
that were picked up, and teach.json. Gemini works out the rule from them in the agent's first
step, one request with a few photos.

In the simulator, --simulate-hand plays the person: a hand reaches in and sorts two parts.
"""

import asyncio
import io
import json
import sys
import urllib.request
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageDraw

from showme.camera import OverheadCamera
from showme.gemini import closeup
from showme.skills import Robot
from showme.table import TableMap, load_table, new_part_spots, ok_slots, tray_slots
from showme.watch import area_at, capture_demo, changed_spots, to_rgb, watch_point

RECORDS = Path(__file__).resolve().parents[1] / "records"
PRACTICE_TABLE = Path(__file__).resolve().parents[1] / "table_a4_practice.json"
MAX_RINGS = 6


def _ring(jpeg: bytes, spots: list[dict], colour=(255, 140, 0)) -> bytes:
    img = Image.open(io.BytesIO(jpeg)).convert("RGB")
    draw = ImageDraw.Draw(img)
    r = img.width * 0.035
    for i, spot in enumerate(spots[:MAX_RINGS], 1):
        u, v = spot["pixel"]
        draw.ellipse([u - r, v - r, u + r, v + r], outline=colour, width=4)
        draw.text((u + r + 3, v - r), f"C{i} {spot.get('kind', '')}", fill=colour)
    out = io.BytesIO()
    img.save(out, "JPEG", quality=90)
    return out.getvalue()


def _side_by_side(before: bytes, after: bytes) -> bytes:
    a, b = (Image.open(io.BytesIO(j)).convert("RGB") for j in (before, after))
    out = Image.new("RGB", (a.width + b.width + 10, max(a.height, b.height)), "white")
    out.paste(a, (0, 0))
    out.paste(b, (a.width + 10, 0))
    draw = ImageDraw.Draw(out)
    draw.text((8, 8), "BEFORE", fill=(255, 140, 0))
    draw.text((a.width + 18, 8), "AFTER", fill=(255, 140, 0))
    buf = io.BytesIO()
    out.save(buf, "JPEG", quality=85)
    return buf.getvalue()


def _sim(path: str, body: dict) -> dict:
    request = urllib.request.Request(f"http://127.0.0.1:8800{path}", method="POST", data=json.dumps(body).encode())
    return json.load(urllib.request.urlopen(request, timeout=10))


async def _simulated_hand(table: dict, state: dict, watching: asyncio.Event) -> None:
    """Simulator only: a person's hand sorts a good part into OK and a reject into the tray,
    once the camera is watching (it starts slower on a slower computer)."""
    call = _sim
    await watching.wait()
    await asyncio.sleep(1.5)  # a moment of still mat after BEFORE
    tray = tray_slots(state["tray"], table)[0]
    for name, (x, y) in (("good1", ok_slots(table)[0]), ("reject1", tray)):
        start = state["blocks"][name]["xy"]
        for k in range(6):  # reach in, take the part along, let go
            t = k / 5
            px, py = start[0] + (x - start[0]) * t, start[1] + (y - start[1]) * t
            call("/hand", {"tip": [px, py]})
            if k:
                call("/move", {"name": name, "x": px, "y": py})
            await asyncio.sleep(0.4)
    call("/hand", {"tip": None})


def deal_new_parts(names: tuple[str, ...] = ("reject2", "odd")) -> None:
    """Simulator only: a fresh table for a run: these parts in NEW PARTS, every other part off
    the table, the tray emptied."""
    table = load_table()

    def call(path, body):
        request = urllib.request.Request(f"http://127.0.0.1:8800{path}", method="POST", data=json.dumps(body).encode())
        return json.load(urllib.request.urlopen(request, timeout=10))

    state = call("/reset", {})
    for i, name in enumerate(state["blocks"]):
        call("/move", {"name": name, "x": 2.0 + 0.1 * i, "y": 2.0})
    for name, (x, y) in zip(names, new_part_spots(table), strict=False):
        call("/move", {"name": name, "x": x, "y": y})
    print(f"Simulator: new parts in NEW PARTS: {', '.join(names)}.")


def _judge_brings_parts(table: dict) -> None:
    """Simulator only: two new parts arrive in NEW PARTS, one with a mark never shown."""
    for name, (x, y) in zip(("reject2", "odd"), new_part_spots(table), strict=False):
        request = urllib.request.Request("http://127.0.0.1:8800/move", method="POST",
                                         data=json.dumps({"name": name, "x": x, "y": y}).encode())
        urllib.request.urlopen(request, timeout=10)


async def practice(camera_name: str) -> None:
    """At home, camera only (A4 practice mat, no arm): try the watching. Shows BEFORE and AFTER
    with the changes ringed; saves nothing for the agent."""
    table = load_table(PRACTICE_TABLE)
    camera = OverheadCamera.from_name(camera_name)
    table_map = TableMap.from_image(to_rgb(await camera.jpeg()), table)
    while True:
        before, after = await capture_demo(camera.jpeg)
        spots = changed_spots(to_rgb(before), to_rgb(after), table_map, table)
        preview = RECORDS / "teach_preview.jpg"
        RECORDS.mkdir(exist_ok=True)
        preview.write_bytes(_side_by_side(_ring(before, spots), _ring(after, spots)))
        print(f"{len(spots)} place(s) changed: " + ", ".join(
            f"C{i} {s['kind']} ({s['xy'][0]:.3f}, {s['xy'][1]:.3f})" for i, s in enumerate(spots[:MAX_RINGS], 1)))
        print(f"See {preview}. Move things again to try once more, or Ctrl+C to stop.")


async def teach_photos(camera_name: str = "sim", manual: bool = False, said: str = "",
                       simulate_hand: bool = False, assume_yes: bool = False) -> Path | None:
    table = load_table()
    async with Robot.connect("teach with photos") as robot:  # holds the arm still while hands are in
        await robot.park()
        camera = OverheadCamera.from_name(camera_name, robot.station)
        first = await camera.jpeg()
        try:
            table_map = TableMap.from_image(to_rgb(first), table)
        except Exception as error:  # noqa: BLE001 - no markers: say so plainly
            print(f"The camera doesn't see the mat's markers ({error}). Run the camera check first.")
            return None
        while True:
            if manual:
                await asyncio.to_thread(input, "Press Enter for the BEFORE photo...")
                before = await camera.jpeg()
                await asyncio.to_thread(input, "Sort the parts with your hands, take your hands away, then press Enter for AFTER...")
                after = await camera.jpeg()
            else:
                watching = asyncio.Event()
                hand = None
                if simulate_hand:  # the starting table first, then the hand once the camera watches
                    _sim("/hand", {"tip": None})
                    start = _sim("/reset", {})  # the scene's starting table: two parts in NEW PARTS
                    hand = asyncio.create_task(_simulated_hand(table, start, watching))
                before, after = await capture_demo(camera.jpeg, watching=watching)
                if hand:
                    await hand
            spots = changed_spots(to_rgb(before), to_rgb(after), table_map, table)
            preview = RECORDS / "teach_preview.jpg"
            RECORDS.mkdir(exist_ok=True)
            preview.write_bytes(_side_by_side(_ring(before, spots), _ring(after, spots)))
            print(f"BEFORE and AFTER: {preview} ({len(spots)} place(s) changed)")
            if not spots:
                print("Nothing seems to have moved. Try again.")
                continue
            if assume_yes or simulate_hand:
                break
            answer = await asyncio.to_thread(input, "Use these? Enter = yes, r = redo: ")
            if answer.strip().lower() != "r":
                break
    if not (said or assume_yes or simulate_hand):  # optional: the rule in the person's own words
        said = (await asyncio.to_thread(input, "Say the rule in a few words if you like (Enter to skip): ")).strip()
    folder = RECORDS / f"photos-{datetime.now().strftime('%H%M%S')}"
    folder.mkdir(parents=True)
    (folder / "before.jpg").write_bytes(before)
    (folder / "after.jpg").write_bytes(after)
    (folder / "before_marked.jpg").write_bytes(_ring(before, spots))
    (folder / "after_marked.jpg").write_bytes(_ring(after, spots))
    for i, spot in enumerate(spots[:MAX_RINGS], 1):  # each part where it can be seen: before if taken, after if put down
        (folder / f"closeup_C{i}.jpg").write_bytes(
            closeup(before if spot["kind"] == "taken from" else after, *spot["pixel"], f"C{i}"))
    (folder / "teach.json").write_text(json.dumps({
        "mode": "photos", "said": said,
        "changed": [{"label": f"C{i}", "kind": s["kind"], "xy": [round(v, 3) for v in s["xy"]]}
                    for i, s in enumerate(spots[:MAX_RINGS], 1)],
    }, indent=2))
    (RECORDS / "latest.txt").write_text(folder.name)
    print(f"Saved records/{folder.name}: the agent learns the rule from it in its first step.")
    if simulate_hand:  # play judge: new parts arrive for the robot
        await asyncio.to_thread(_judge_brings_parts, table)
        print("Judge put two new parts in NEW PARTS: reject2 and odd.")
    return folder


async def point_test(camera_name: str, practice_mat: bool = False) -> None:
    """Camera only, no arm: point at the mat and see where the robot thinks you pointed."""
    table = load_table(PRACTICE_TABLE) if practice_mat else load_table()
    camera = OverheadCamera.from_name(camera_name)
    print("Keep your hands off the mat for a moment...")
    ref = to_rgb(await camera.jpeg())
    table_map = TableMap.from_image(ref, table)
    print("Now point with one finger and hold still for a second. Ctrl+C to stop.")
    last = None
    while True:
        x, y, _ = await watch_point(camera.jpeg, ref, table_map, 0.0, away_from=last, away_m=0.03)
        print(f"  pointed at ({x:.3f}, {y:.3f}) m: {area_at(x, y, table) or 'outside the marked areas'}")
        last = (x, y)


if __name__ == "__main__":
    asyncio.run(teach_photos(*sys.argv[1:2]))
