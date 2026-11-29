"""Show me once: show the robot a task with your hand, then Gemini repeats it.

Start the station and a simulator first:  ./start.sh show
Then, in another terminal tab:

  uv run python show_me_once.py calibrate     check the camera sees the mat markers; saves records/calibration.jpg
  uv run python show_me_once.py pick-test     (simulator only) pick each block and drop it in the tray
  uv run python show_me_once.py mirror        open http://127.0.0.1:8810/hand: the arm follows your hand
  uv run python show_me_once.py understand    Gemini reads the latest Show record and names the task
  uv run python show_me_once.py understand --video clip.mp4   or: Gemini learns the job from a phone video
  uv run python show_me_once.py do            Gemini repeats that task from the overhead camera (fixed script)
  uv run python show_me_once.py agent         an AI agent does the job itself by writing Python (see showme/agent.py)
  uv run python show_me_once.py sim-demo      (simulator only) record a demonstration without a hand, then play judge
  uv run python show_me_once.py grip-check    measure how far the gripper closes empty vs on a part (real arm: run first)
  uv run python show_me_once.py calibrate-arm the arm measures where its base really stands and corrects for it
  uv run python show_me_once.py eval --runs 20  (simulator) score the agent on random tables, hands-off
  uv run python show_me_once.py vision-test --camera usb:1   no arm needed: how well Gemini finds real objects on the mat
  uv run python show_me_once.py find-camera   which USB camera sees the mat? prints e.g. usb:1 (no arm or station needed)
  uv run python show_me_once.py skill-save --skill NAME    save the latest teaching as a named skill
  uv run python show_me_once.py skills        list the saved skills (./run.sh NAME does one)
  uv run python show_me_once.py teach-photos  teach with photos: sort a few parts by hand between BEFORE and AFTER
  uv run python show_me_once.py point-test --camera usb:0 --practice-mat   camera only: where am I pointing?
  uv run python show_me_once.py arm-check     real arm: is the plugged-in SO-101 registered on this computer? (no station needed)
  uv run python show_me_once.py doctor        check key, Gemini models, station, camera and markers (add --camera)
  uv run python show_me_once.py make-video    build the 1-minute demo video from film/ and video_shots.json
  uv run python show_me_once.py record-sim --out film/4_do.mp4 --seconds 25   record simulator footage

Add --camera table to use a real overhead camera through RUA (start RUA with --camera table=0),
or --camera usb:1 to read a USB webcam directly (on a Mac, usb:0 is usually the built-in camera).
"""

import argparse
import asyncio
import json
import sys
import urllib.request
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageDraw

from showme.camera import OverheadCamera
from showme.skills import Robot
from showme.table import (
    TableMap,
    in_safe_box,
    load_table,
    marker_corners,
    new_part_spots,
    ok_slots,
    tray_slots,
    work_zone_polygon,
)

RECORDS = Path(__file__).resolve().parent / "records"


async def calibrate(camera_name: str) -> None:
    async with Robot.connect("calibrate") as robot:
        await robot.park()
        camera = OverheadCamera.from_name(camera_name, robot.station)
        rgb = await camera.rgb()
    table = load_table()
    tm = TableMap.from_image(rgb, table)
    img = Image.fromarray(rgb)
    draw = ImageDraw.Draw(img)
    draw.polygon([tm.table_to_pixel(x, y) for x, y in work_zone_polygon(table)], outline=(0, 200, 255), width=3)
    for mid in table["markers"]["centres"]:
        draw.polygon([tm.table_to_pixel(x, y) for x, y in marker_corners(table, int(mid))],
                     outline=(255, 255, 0), width=3)
    RECORDS.mkdir(exist_ok=True)
    img.save(RECORDS / "calibration.jpg")
    print("Found the mat markers. Saved records/calibration.jpg: yellow squares should sit on the markers,")
    print("and the blue outline is the work zone (the grey area on the mat): part and tray centres stay inside.")


async def pick_test() -> None:
    def scene() -> dict:
        return json.load(urllib.request.urlopen("http://127.0.0.1:8800/state", timeout=5))

    async with Robot.connect("pick test") as robot:
        await robot.park()
        # Only the parts on the table: a scene keeps the parts it isn't using off the table.
        on_table = [n for n, b in scene()["blocks"].items() if not b["in_tray"] and in_safe_box(*b["xy"], robot.table)]
        for name in on_table:
            s = scene()
            await robot.pick_at(*s["blocks"][name]["xy"])
            await robot.drop_at(*s["tray"]["xy"])
            print(f"{name:7} in the tray: {'yes' if scene()['blocks'][name]['in_tray'] else 'NO'}")
        await robot.park()


async def sim_demo(odd: bool, said: str = "") -> None:
    """Simulator only: record a demonstration without a hand by moving parts through the
    simulator, then play judge by changing the scene. Gives the agent something to do."""
    def call(path, body=None):
        request = urllib.request.Request(f"http://127.0.0.1:8800{path}", method="POST" if body is not None else "GET",
                                         data=json.dumps(body).encode() if body is not None else None)
        return json.load(urllib.request.urlopen(request, timeout=10))

    async with Robot.connect("sim demo") as robot:
        call("/reset", {})
        await robot.park()
        camera = OverheadCamera.from_name("sim")
        before = await camera.jpeg()
        tm = TableMap.from_image(await camera.rgb(), robot.table)
        s = call("/state")
        if s.get("scene") == "sorting":
            ok, tray = ok_slots(robot.table)[0], tray_slots(s["tray"], robot.table)[0]
            moves = [("good1", ok), ("reject1", tray)]
            spots = new_part_spots(robot.table)
            judge = [("reject2", spots[0]), ("odd" if odd else "good2", spots[1])]
        else:
            moves = [("purple", s["tray"]["xy"])]
            judge = [("purple", (0.15, 0.06)), ("tray", (0.17, -0.06))]
        events = []
        for name, (x, y) in moves:
            events.append({"type": "pick", "xy": s["blocks"][name]["xy"]})
            call("/move", {"name": name, "x": x, "y": y})
            events.append({"type": "drop", "xy": [x, y]})
        after = await camera.jpeg()
    for event in events:
        event["pixel_in_before"] = [round(v) for v in tm.table_to_pixel(*event["xy"])]
    folder = RECORDS / f"simdemo-{datetime.now().strftime('%H%M%S')}"
    folder.mkdir(parents=True)
    (folder / "before.jpg").write_bytes(before)
    (folder / "after.jpg").write_bytes(after)
    (folder / "events.json").write_text(json.dumps({"events": events, "said": said}, indent=2))
    (RECORDS / "latest.txt").write_text(folder.name)
    for name, (x, y) in judge:
        call("/move", {"name": name, "x": x, "y": y})
    print(f"Show record saved in records/{folder.name} ({len(moves)} grab-and-drop).")
    print("Judge changed the scene: " + ", ".join(f"{n} to ({x}, {y})" for n, (x, y) in judge))


def find_camera(practice: bool) -> int:
    """Print which USB camera sees the mat, as the last line: 'usb:N'. Exit code 1 if none does."""
    from showme.camera import find_usb_camera

    table = load_table(Path(__file__).parent / "table_a4_practice.json") if practice else load_table()
    best, seen = find_usb_camera(table, RECORDS / "cameras")
    if not seen:
        print("No USB camera answered. Plug the webcam in. On a Mac, allow camera access for your terminal app\n"
              "in System Settings > Privacy & Security > Camera, then open a new terminal and try again.")
        return 1
    for c in seen:
        print(f"  usb:{c['index']}  {c['size']}  {c['markers']} of 4 mat markers  (records/cameras/camera_usb{c['index']}.jpg)")
    if best is None:
        print("No camera sees the mat. Put the whole printed mat in view of the overhead camera, flat, without glare.")
        return 1
    print(f"The overhead camera is:\nusb:{best}")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", choices=["calibrate", "pick-test", "mirror", "understand", "do", "agent", "sim-demo", "calibrate-arm", "eval", "vision-test", "grip-check", "make-video", "record-sim", "doctor", "find-camera", "arm-check", "teach-photos", "point-test", "skill-save", "skills", "sim-deal"])
    parser.add_argument("--camera", default="sim", help="'sim' (default), a RUA camera name such as 'table', or usb:N for a USB webcam read directly")
    parser.add_argument("--record", help="Show record folder name in records/ (default: the latest)")
    parser.add_argument("--fake-gemini", action="store_true",
                        help="simulator only: answer from the simulator's own state instead of calling Gemini")
    parser.add_argument("--fake-brain", action="store_true",
                        help="agent step, simulator only: a scripted stand-in instead of an AI model")
    parser.add_argument("--max-turns", type=int, default=20, help="agent step: most code cells the model may write")
    parser.add_argument("--video", type=Path, help="understand step: learn the job from a phone video (Gemini only)")
    parser.add_argument("--runs", type=int, help="eval: how many random runs (default 10); vision-test: how many photos (default 1)")
    parser.add_argument("--seed", type=int, default=1, help="eval: random seed (same seed = same tables)")
    parser.add_argument("--odd-every", type=int, default=3, help="eval: every Nth run includes the unknown part (0 = never)")
    parser.add_argument("--yes", action="store_true", help="calibrate-arm, grip-check: save the result without asking (simulator)")
    parser.add_argument("--out", type=Path, help="record-sim: where to save the clip, e.g. film/4_do.mp4")
    parser.add_argument("--seconds", type=float, default=20, help="record-sim: how long to record")
    parser.add_argument("--view", default="front", choices=["front", "top", "close"], help="record-sim: which camera")
    parser.add_argument("--approve-plans", action="store_true",
                        help="agent: wait for a person's OK on each plan before the arm moves")
    parser.add_argument("--practice-mat", action="store_true",
                        help="vision-test, doctor, find-camera: use the A4 practice mat (mat_A4_practice.pdf) instead of the A3 mat")
    parser.add_argument("--said", default="", help='sim-demo: what the person "said" while showing, e.g. "red marks are rejects"')
    parser.add_argument("--skill", help="agent: do this saved skill; skill-save: the name to save the latest teaching as")
    parser.add_argument("--manual", action="store_true", help="teach-photos: press Enter for BEFORE and AFTER instead of watching")
    parser.add_argument("--simulate-hand", action="store_true", help="teach-photos, simulator: a simulated hand sorts two parts")
    parser.add_argument("--odd", action="store_true", help="sim-demo, sorting scene: the judge adds a part never seen before")
    args = parser.parse_args()
    if args.step == "calibrate":
        asyncio.run(calibrate(args.camera))
    elif args.step == "pick-test":
        asyncio.run(pick_test())
    elif args.step == "mirror":
        from showme.mirror import run_mirror
        asyncio.run(run_mirror(args.camera))
    elif args.step == "eval":
        from showme.bench import run_bench
        asyncio.run(run_bench(args.runs or 10, args.fake_brain, args.max_turns, args.seed, args.odd_every))
    elif args.step == "doctor":
        from showme.doctor import doctor
        raise SystemExit(1 if doctor(args.camera, practice=args.practice_mat) else 0)
    elif args.step == "find-camera":
        raise SystemExit(find_camera(args.practice_mat))
    elif args.step == "make-video":
        from showme.make_video import make_video
        make_video()
    elif args.step == "record-sim":
        from showme.make_video import record_sim
        record_sim(args.out or Path("film/clip.mp4"), seconds=args.seconds, view=args.view)
    elif args.step == "grip-check":
        from showme.grip_check import grip_check
        asyncio.run(grip_check(args.camera, assume_yes=args.yes))
    elif args.step == "teach-photos" and args.practice_mat:
        from showme.teach_photos import practice
        asyncio.run(practice(args.camera))
    elif args.step == "teach-photos":
        from showme.teach_photos import teach_photos
        if asyncio.run(teach_photos(args.camera, manual=args.manual, said=args.said,
                                    simulate_hand=args.simulate_hand, assume_yes=args.yes)) is None:
            sys.exit(1)  # nothing was taught: don't let ./show.sh save an older teaching under this name
    elif args.step == "point-test":
        from showme.teach_photos import point_test
        asyncio.run(point_test(args.camera, args.practice_mat))
    elif args.step == "arm-check":
        from showme.arm_setup import main as arm_check
        sys.exit(arm_check())
    elif args.step == "vision-test":
        from showme.vision_test import vision_test
        asyncio.run(vision_test(args.camera, runs=args.runs or 1, fake=args.fake_gemini, practice=args.practice_mat))
    elif args.step == "calibrate-arm":
        from showme.calibrate_arm import calibrate_arm
        asyncio.run(calibrate_arm(args.camera, assume_yes=args.yes))
    elif args.step == "sim-demo":
        asyncio.run(sim_demo(args.odd, args.said))
    elif args.step == "skill-save":
        from showme.library import save
        save(args.skill or input("Name this skill (e.g. sort-rejects): "), args.record)
    elif args.step == "skills":
        from showme.library import list_skills
        list_skills()
    elif args.step == "sim-deal":
        from showme.teach_photos import deal_new_parts
        deal_new_parts()
    elif args.step == "agent":
        from showme.agent import run_job
        from showme.library import record_of
        if args.skill:
            record = record_of(args.skill).name
            print(f"Skill '{args.skill}' (taught in records/{record})")
        else:
            record = args.record or (RECORDS / "latest.txt").read_text().strip()
        asyncio.run(run_job(RECORDS / record, args.camera, fake=args.fake_brain, max_turns=args.max_turns,
                            approve_plans=args.approve_plans))
    elif args.step == "understand" and args.video:
        from showme import gemini
        gemini.understand_video(args.video, RECORDS)
    else:
        from showme import gemini
        record = args.record or (RECORDS / "latest.txt").read_text().strip()
        run = gemini.understand if args.step == "understand" else gemini.repeat
        asyncio.run(run(RECORDS / record, args.camera, fake=args.fake_gemini))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("stopped")
        sys.exit(130)  # a stopped step is not a finished one: go.sh and ./show.sh must not carry on
