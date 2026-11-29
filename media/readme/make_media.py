"""Re-takes the README pictures from a simulator run, so they show the parts as printed.

    ./start.sh sorting                      # in one terminal, wait for READY
    uv run python media/readme/make_media.py

Records the recorded demonstration and the agent's job (scripted stand-in, no key needed),
answers the robot's question like a person would, and writes:
  media/readme/hero.jpg      the arm placing a part, front view
  media/readme/overhead.jpg  what the overhead camera sees before the job
  media/readme/demo.gif      the whole job with a caption from the big-screen status
"""

import json
import subprocess
import sys
import threading
import time
import urllib.request
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
SIM, STAGE = "http://127.0.0.1:8800", "http://127.0.0.1:8811"
GIF_SIZE, GIF_FRAME_MS, GIF_MAX_FRAMES = (720, 405), 200, 220
HERO_SIZE = (560, 420)
ANSWER = "Put it in the reject tray."


def get(url: str, timeout: float = 5) -> bytes:
    return urllib.request.urlopen(url, timeout=timeout).read()


def run(*args: str) -> None:
    subprocess.run(["uv", "run", "python", "show_me_once.py", *args], cwd=ROOT, check=True)


def caption(img: Image.Image, text: str) -> Image.Image:
    img = img.copy()
    d = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=22)
    d.rectangle([0, img.height - 44, img.width, img.height], fill=(20, 20, 24))
    d.text((14, img.height - 22), text[:70], fill="white", font=font, anchor="lm")
    return img


def main() -> None:
    urllib.request.urlopen(urllib.request.Request(f"{SIM}/reset", method="POST"), timeout=5)
    run("sim-demo", "--odd", "--said", "red marks are rejects", "--fake-gemini")
    (OUT / "overhead.jpg").write_bytes(get(f"{SIM}/frame/top.jpg"))

    frames: list[tuple[Image.Image, str, bool]] = []  # front view, caption, placing into the tray
    done = threading.Event()
    answered = []

    def record() -> None:
        while not done.is_set():
            tick = time.monotonic()
            try:
                status = json.loads(get(f"{STAGE}/stage-status", 2))
                text = status["question"] and "Robot: " + status["question"] or status["doing"] or ""
                into_tray = "tray" in (status["doing"] or "").lower()
            except OSError:
                text, into_tray = "", False
            frames.append((Image.open(BytesIO(get(f"{SIM}/frame/front.jpg"))).convert("RGB"), text, into_tray))
            if status_question(text) and not answered:
                answered.append(text)
                time.sleep(2)  # let the question show, then answer as a person would
                body = json.dumps({"text": ANSWER}).encode()
                urllib.request.urlopen(urllib.request.Request(f"{STAGE}/answer", data=body,
                                       headers={"Content-Type": "application/json"}), timeout=5)
            time.sleep(max(0.0, 0.25 - (time.monotonic() - tick)))

    agent = subprocess.Popen(["uv", "run", "python", "show_me_once.py", "agent", "--fake-brain"],
                             cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    recorder = threading.Thread(target=record, daemon=True)
    for line in agent.stdout:
        if not recorder.is_alive() and "turn" in line:
            recorder.start()
        if "Shift report" in line:
            time.sleep(2)
            break
    done.set()
    recorder.join()
    agent.terminate()
    if not frames:
        sys.exit("No frames recorded: is the simulator running (./start.sh sorting)?")

    tray_frames = [f for f, _, t in frames if t] or [frames[len(frames) * 2 // 3][0]]
    hero = tray_frames[len(tray_frames) // 2]
    hero.resize(HERO_SIZE).save(OUT / "hero.jpg", quality=88)

    step = max(1, len(frames) // GIF_MAX_FRAMES)
    picked = frames[::step]
    gif = []
    for img, text, _ in picked:
        w, h = img.size
        crop_h = round(w * GIF_SIZE[1] / GIF_SIZE[0])
        top = max(0, (h - crop_h) // 2)
        gif.append(caption(img.crop((0, top, w, top + crop_h)).resize(GIF_SIZE), text))
    gif += [gif[-1]] * 10  # hold the finished table
    # one shared 64-colour palette, no dithering: keeps the GIF small enough for a README
    palette = gif[len(gif) // 2].quantize(colors=64, method=Image.Quantize.MEDIANCUT)
    small = [g.quantize(palette=palette, dither=Image.Dither.NONE) for g in gif]
    small[0].save(OUT / "demo.gif", save_all=True, append_images=small[1:], duration=GIF_FRAME_MS * step,
                  loop=0, optimize=True)
    print(f"hero.jpg, overhead.jpg and demo.gif ({len(gif)} frames) written to {OUT}")


def status_question(text: str) -> bool:
    return text.startswith("Robot: ")


if __name__ == "__main__":
    main()
