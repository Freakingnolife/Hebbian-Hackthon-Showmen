"""make-video: build the 1-minute demo video from a folder of clips, in about a minute.

    uv run python show_me_once.py make-video            # film/ + video_shots.json -> records/demo.mp4
    uv run python show_me_once.py record-sim --out film/4_do.mp4 --seconds 25   # simulator footage

video_shots.json lists the shots in order: title cards, and clips with a caption each. Drop
the clips into film/ with the names it gives (phone videos, Mac screen recordings, photos
such as the agent's plan_1.jpg all work). A missing clip becomes a grey placeholder, so a
draft can be built at any time. The result is 1920x1080, 30 fps, H.264: ready for YouTube.

ffmpeg comes with the project (imageio-ffmpeg), so nothing else needs installing.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent.parent
SHOTS = HERE / "video_shots.json"
FILM = HERE / "film"
OUT = HERE / "records" / "demo.mp4"
W, H, FPS = 1920, 1080, 30
CLIP_TYPES = (".mp4", ".mov", ".m4v", ".jpg", ".jpeg", ".png")
AUDIO_TYPES = (".m4a", ".mp3", ".wav", ".aac")


def ffmpeg() -> str:
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, RuntimeError):  # fall back to one on the PATH
        found = shutil.which("ffmpeg")
        if not found:
            raise SystemExit("No ffmpeg: run 'uv sync' (it installs imageio-ffmpeg).") from None
        return found


def _run(args: list[str]) -> None:
    result = subprocess.run([ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", *args],
                            capture_output=True, text=True, check=False)
    if result.returncode:
        raise SystemExit(f"ffmpeg failed: {result.stderr.strip()[-600:]}")


def _font(size: int):
    return ImageFont.load_default(size=size)


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, width: int) -> list[str]:
    lines, line = [], ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if draw.textlength(trial, font=font) <= width:
            line = trial
        else:
            lines.append(line)
            line = word
    return [*lines, line] if line else lines


def card(title: str, sub: str = "", tone: str = "#111111") -> Image.Image:
    img = Image.new("RGB", (W, H), tone)
    d = ImageDraw.Draw(img)
    big, small = _font(96), _font(48)
    title_lines = _wrap(d, title, big, W - 300)
    sub_lines = _wrap(d, sub, small, W - 400) if sub else []
    total = len(title_lines) * 115 + (40 + len(sub_lines) * 64 if sub_lines else 0)
    y = (H - total) / 2
    for line in title_lines:
        d.text((W / 2, y), line, font=big, fill="white", anchor="mt")
        y += 115
    y += 40
    for line in sub_lines:
        d.text((W / 2, y), line, font=small, fill="#bbbbbb", anchor="mt")
        y += 64
    return img


def caption_layer(text: str, corner: str = "") -> Image.Image:
    """A transparent 1920x1080 layer with the caption in a dark band near the bottom, and an
    optional note in the top-left corner (e.g. "Simulator")."""
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    if corner:
        small = _font(40)
        d.rounded_rectangle([40, 40, 40 + d.textlength(corner, font=small) + 48, 112], radius=18, fill=(0, 0, 0, 170))
        d.text((64, 76), corner, font=small, fill="#ffd34d", anchor="lm")
    font = _font(56)
    width = d.textlength(text, font=font)
    x0, y0 = (W - width) / 2 - 36, H - 170
    d.rounded_rectangle([x0, y0, x0 + width + 72, y0 + 100], radius=24, fill=(0, 0, 0, 190))
    d.text((W / 2, y0 + 50), text, font=font, fill="white", anchor="mm")
    return layer


def _find(name: str) -> Path | None:
    for ext in CLIP_TYPES:
        for path in (FILM / f"{name}{ext}", FILM / f"{name}{ext.upper()}"):
            if path.exists():
                return path
    return None


def _segment(shot: dict, i: int, work: Path, corner: str = "") -> tuple[Path, str]:
    """Render one shot to a uniform H.264 segment; returns (path, what it used)."""
    seconds = float(shot["seconds"])
    out = work / f"seg_{i:02d}.mp4"
    encode = ["-r", str(FPS), "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
              "-t", f"{seconds}", "-an", str(out)]
    fit = (f"scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color=black,"
           f"setsar=1,fps={FPS}")
    if "card" in shot:
        still = work / f"card_{i:02d}.png"
        card(shot["card"], shot.get("sub", "")).save(still)
        _run(["-loop", "1", "-i", str(still), "-vf", fit, *encode])
        return out, "title card"
    source = _find(shot["file"])
    caption = work / f"cap_{i:02d}.png"
    caption_layer(shot.get("caption", ""), corner).save(caption)
    if source is None:
        still = work / f"missing_{i:02d}.png"
        card(f"[{shot['file']}]", f"Drop film/{shot['file']}.mp4 here: {shot.get('caption', '')}", "#3a3a3a").save(still)
        _run(["-loop", "1", "-i", str(still), "-vf", fit, *encode])
        return out, "MISSING: placeholder"
    if source.suffix.lower() in (".jpg", ".jpeg", ".png"):
        inputs = ["-loop", "1", "-i", str(source)]
        video = f"[0:v]{fit}[v]"
    else:
        speed = float(shot.get("speed", 1))
        inputs = ["-ss", f"{float(shot.get('start', 0))}", "-i", str(source)]
        # a clip shorter than the shot holds its last frame
        video = f"[0:v]setpts=PTS/{speed},{fit},tpad=stop_mode=clone:stop_duration={seconds}[v]"
    _run([*inputs, "-loop", "1", "-i", str(caption),
          "-filter_complex", f"{video};[v][1:v]overlay=0:0:shortest=0[o]", "-map", "[o]", *encode])
    return out, source.name


def make_video(out: Path = OUT, shots_file: Path = SHOTS) -> Path:
    plan = json.loads(shots_file.read_text())
    shots, corner = plan["shots"], plan.get("corner_note", "")
    FILM.mkdir(exist_ok=True)
    out.parent.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        segments = []
        for i, shot in enumerate(shots, 1):
            path, used = _segment(shot, i, work, corner)
            segments.append(path)
            print(f"shot {i:2d} ({shot['seconds']:>4} s): {used}", flush=True)
        listing = work / "list.txt"
        listing.write_text("".join(f"file '{p}'\n" for p in segments))
        joined = work / "joined.mp4"
        _run(["-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy", str(joined)])
        voice = next((p for ext in AUDIO_TYPES for p in [FILM / f"voiceover{ext}"] if p.exists()), None)
        audio = ["-i", str(voice)] if voice else ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000"]
        _run(["-i", str(joined), *audio, "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac",
              "-b:a", "160k", "-shortest", "-movflags", "+faststart", str(out)])
    total = sum(float(s["seconds"]) for s in shots)
    shown = out.resolve().relative_to(HERE) if out.resolve().is_relative_to(HERE) else out
    print(f"\nSaved {shown}: {total:.0f} s, {W}x{H}"
          f"{', with the voice-over' if voice else ', silent (add film/voiceover.m4a for sound)'}. "
          f"Built in {time.monotonic() - started:.0f} s.")
    if total > 60:
        print(f"WARNING: {total:.0f} s is over the 1-minute limit: shorten some shots in video_shots.json.")
    return out


def record_sim(out: Path, seconds: float = 20, view: str = "front", fps: int = 10) -> Path:
    """Record simulator footage (front, top or close camera) to an MP4, for a draft or backup video."""
    url = f"http://127.0.0.1:8800/frame/{view}.jpg?big"
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        frames, end, n = Path(tmp), time.monotonic() + seconds, 0
        print(f"Recording the simulator's {view} camera for {seconds:.0f} s...", flush=True)
        while time.monotonic() < end:
            tick = time.monotonic()
            (frames / f"{n:05d}.jpg").write_bytes(urllib.request.urlopen(url, timeout=5).read())
            n += 1
            time.sleep(max(0.0, 1 / fps - (time.monotonic() - tick)))
        _run(["-framerate", str(n / seconds), "-i", str(frames / "%05d.jpg"), "-c:v", "libx264",
              "-pix_fmt", "yuv420p", "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2", str(out)])
    print(f"Saved {out} ({n} frames)")
    return out
