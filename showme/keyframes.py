"""Sharp stills from a teaching video, picked where the hands pause.

When a person sorts parts by hand, the hand slows down at the two moments that matter: when it
grabs a part and when it lets go. Those frames are also the sharpest (no motion blur). We find
them with plain frame differencing, then send them to Gemini as high-detail stills with their
times, next to the video itself, so it can read marks and colours it might blur past.

Idea from motion-energy segmentation in robot teach-by-video projects; this is our own code.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

SAMPLE_FPS = 10        # how often we measure motion
MIN_GAP_S = 0.6        # two stills at least this far apart
STILL_WIDTH = 1024     # stills are sent at this width (Gemini reads small print better)


def _energy(video: Path) -> tuple[np.ndarray, np.ndarray, float]:
    """Motion energy over time: mean absolute change between sampled, shrunk grey frames."""
    import cv2

    clip = cv2.VideoCapture(str(video))
    fps = clip.get(cv2.CAP_PROP_FPS) or 30.0
    step = max(1, round(fps / SAMPLE_FPS))
    energy, times, previous, index = [], [], None, 0
    while True:
        ok, frame = clip.read()
        if not ok:
            break
        if index % step == 0:
            small = cv2.resize(frame, (160, max(1, round(160 * frame.shape[0] / frame.shape[1]))))
            grey = cv2.GaussianBlur(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), (5, 5), 0).astype(np.float32)
            energy.append(0.0 if previous is None else float(np.abs(grey - previous).mean()))
            times.append(index / fps)
            previous = grey
        index += 1
    clip.release()
    e = np.array(energy)
    if len(e) > 1:
        e[0] = e[1]
    if len(e) >= 3:  # light smoothing so one noisy frame is not a "pause"
        e = np.convolve(np.pad(e, 1, mode="edge"), np.ones(3) / 3, mode="valid")
    return e, np.array(times), index / fps


def pause_times(energy: np.ndarray, times: np.ndarray, most: int = 8) -> list[float]:
    """Times worth a still: the start and end of the clip, plus the clearest pauses in the
    hand's movement (local dips in motion while the person is working)."""
    if len(times) == 0:
        return []
    if len(times) < 5:
        return [float(t) for t in times[:most]]
    rest, busy = float(np.percentile(energy, 10)), float(np.percentile(energy, 95))
    moving = energy > rest + 0.25 * (busy - rest)
    if busy - rest < 0.05 or not moving.any():  # nothing really moves: spread the stills evenly
        return [float(t) for t in np.linspace(times[0], times[-1], min(most, len(times)))]
    first, last = int(np.argmax(moving)), len(moving) - 1 - int(np.argmax(moving[::-1]))
    peak = busy
    dips = []
    for i in range(first + 1, last):
        if energy[i] <= energy[i - 1] and energy[i] <= energy[i + 1]:
            window = slice(max(first, i - SAMPLE_FPS), min(last, i + SAMPLE_FPS) + 1)
            before, after = energy[window.start:i].max(), energy[i + 1:window.stop].max()
            depth = min(before, after) - energy[i]  # how clear a pause this is
            if depth > 0.15 * peak:
                dips.append((depth, i))
    settled = float(times[min(last + 3, len(times) - 1)])  # just after the last move: the final put-down
    chosen: list[float] = [float(times[0]), float(times[-1])]
    if all(abs(settled - c) >= MIN_GAP_S for c in chosen):
        chosen.append(settled)
    for _, i in sorted(dips, reverse=True):
        t = float(times[i])
        if len(chosen) >= most:
            break
        if all(abs(t - c) >= MIN_GAP_S for c in chosen):
            chosen.append(t)
    return sorted(chosen)


def stills(video: Path, most: int = 8) -> list[tuple[float, bytes]]:
    """(time in seconds, JPEG) for the moments worth a close look, oldest first."""
    import cv2

    energy, times, _ = _energy(video)
    picked = pause_times(energy, times, most)
    clip = cv2.VideoCapture(str(video))
    out = []
    for t in picked:
        clip.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
        ok, frame = clip.read()
        if not ok:
            continue
        if frame.shape[1] > STILL_WIDTH:
            frame = cv2.resize(frame, (STILL_WIDTH, round(STILL_WIDTH * frame.shape[0] / frame.shape[1])))
        ok, jpeg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 90])
        if ok:
            out.append((t, jpeg.tobytes()))
    clip.release()
    return out


def clip_seconds(video: Path) -> float:
    import cv2

    clip = cv2.VideoCapture(str(video))
    fps = clip.get(cv2.CAP_PROP_FPS) or 30.0
    frames = clip.get(cv2.CAP_PROP_FRAME_COUNT) or 0
    clip.release()
    return frames / fps


def mmss(t: float) -> str:
    return f"{int(t) // 60}:{int(t) % 60:02d}"
