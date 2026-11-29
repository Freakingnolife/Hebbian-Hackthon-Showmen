"""Film the backup video's clips in the simulator (about 3 minutes), then build the video.

    ./start.sh sorting                       # in one terminal, wait for READY
    uv run python studies/film_backup.py     # fills film/ and builds records/demo_simulator.mp4

For when the real arm can't be filmed in time. It runs the whole story in the simulator and
records the front camera: a (simulated) hand sorts two parts between BEFORE and AFTER, the
robot asks about the part it has never seen, the hand points at it and at the tray, and the
robot shows its plan and sorts the new parts. The job runs with the stand-in brain (no Gemini
key needed), and every clip is marked "Simulator" in the corner.
"""

import asyncio
import json
import queue
import shutil
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from showme.agent import run_job
from showme.make_video import FILM, HERE, _run, make_video
from showme.teach_photos import teach_photos

SIM = "http://127.0.0.1:8800"
FPS = 10
SHOTS = HERE / "video_shots_simulator.json"


def call(path: str, body: dict | None = None) -> dict:
    request = urllib.request.Request(SIM + path, method="POST" if body is not None else "GET",
                                     data=json.dumps(body).encode() if body is not None else None)
    return json.load(urllib.request.urlopen(request, timeout=10))


class Recorder(threading.Thread):
    """Saves the front camera's frames with their times, so clips can be cut afterwards."""

    def __init__(self, folder: Path) -> None:
        super().__init__(daemon=True)
        self.folder, self.times, self.running = folder, [], True

    def run(self) -> None:
        while self.running:
            tick = time.monotonic()
            try:
                jpeg = urllib.request.urlopen(f"{SIM}/frame/front.jpg?big", timeout=5).read()
                (self.folder / f"{len(self.times):06d}.jpg").write_bytes(jpeg)
                self.times.append(tick)
            except OSError:
                pass
            time.sleep(max(0.0, 1 / FPS - (time.monotonic() - tick)))

    def clip(self, start: float, end: float, out: Path) -> None:
        frames = [i for i, t in enumerate(self.times) if start <= t <= end]
        rate = max(1.0, len(frames) / (end - start))  # the frames as they really came: a slow computer renders fewer
        with tempfile.TemporaryDirectory() as tmp:
            for n, i in enumerate(frames):
                shutil.copy(self.folder / f"{i:06d}.jpg", Path(tmp) / f"{n:05d}.jpg")
            _run(["-framerate", f"{rate:.3f}", "-i", str(Path(tmp) / "%05d.jpg"), "-c:v", "libx264",
                  "-pix_fmt", "yuv420p", "-r", "30", str(out)])
        print(f"  {out.name}: {end - start:.0f} s, {rate:.1f} frames a second")


async def main() -> int:
    FILM.mkdir(exist_ok=True)
    call("/reset", {})
    marks: dict[str, float] = {}
    with tempfile.TemporaryDirectory() as tmp:
        recorder = Recorder(Path(tmp))
        recorder.start()
        marks["show"] = time.monotonic()
        record = await teach_photos("sim", simulate_hand=True)
        marks["shown"] = time.monotonic()
        answers: queue.Queue = queue.Queue()
        asked = threading.Event()

        def ask(question: str) -> str:
            marks["ask"] = time.monotonic()
            asked.set()
            return answers.get(timeout=90)

        async def point() -> None:
            await asyncio.to_thread(asked.wait, 300)
            await asyncio.sleep(2)
            state = call("/state")
            for tip in (state["blocks"]["odd"]["xy"], state["tray"]["xy"]):
                call("/hand", {"tip": tip})
                await asyncio.sleep(2.5)
            call("/hand", {"tip": None})
            await asyncio.sleep(1)
            marks["pointed"] = time.monotonic()

        pointer = asyncio.create_task(point())
        summary = await run_job(record, "sim", fake=True, ask_human=ask, page=False, answers=answers)
        await pointer
        await asyncio.sleep(1)
        marks["done"] = time.monotonic()
        recorder.running = False
        recorder.join()
        print("Cutting the clips:")
        recorder.clip(marks["show"], marks["shown"], FILM / "sim_1_show.mp4")
        recorder.clip(marks["ask"], marks["pointed"], FILM / "sim_3_ask.mp4")  # it asks before it moves
        recorder.clip(marks["pointed"], marks["done"], FILM / "sim_5_do.mp4")
    job = sorted(record.glob("agent_*"))[-1]
    shutil.copy(HERE / "records" / "teach_preview.jpg", FILM / "sim_2_understand.jpg")
    shutil.copy(job / "plan_1.jpg", FILM / "sim_4_plan.jpg")
    shutil.copy(job / "final.jpg", FILM / "sim_6_check.jpg")
    lengths = {name: marks[b] - marks[a] for name, a, b in (("show", "show", "shown"), ("ask", "ask", "pointed"), ("do", "pointed", "done"))}
    plan = json.loads(SHOTS.read_text())
    for shot in plan["shots"]:  # play each clip whole, sped up to fit its slot
        key = shot.get("file", "").removeprefix("sim_")[2:]
        if key in lengths:
            shot["speed"] = round(max(1.0, lengths[key] / shot["seconds"]), 2)
    fitted = FILM / "shots_simulator_fitted.json"
    fitted.write_text(json.dumps(plan, indent=2))
    make_video(HERE / "records" / "demo_simulator.mp4", fitted)
    return 0 if summary["finished"] else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
