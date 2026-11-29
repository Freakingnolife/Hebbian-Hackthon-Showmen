"""The overhead camera: the simulator's top camera, a real camera through RUA, or a USB
camera read directly (no RUA station needed, so it works without the arm).

    camera = OverheadCamera.from_name("sim")      # http://127.0.0.1:8800/frame/top.jpg
    camera = OverheadCamera.from_name("table")    # RUA camera started with --camera table=0
    camera = OverheadCamera.from_name("usb:1")    # USB camera 1, straight through OpenCV
    jpeg = await camera.jpeg()

On a Mac the built-in camera is usually usb:0, so a plugged-in webcam is usually usb:1.
"""

import asyncio
import io
import threading
import urllib.request
from pathlib import Path

import numpy as np
from PIL import Image

SIM_URL = "http://127.0.0.1:8800/frame/top.jpg"
USB_SIZE = (1920, 1080)  # asked for; the camera may give less
# Some webcams (a Logitech C922 on a Mac) open at 1920x1080 but never send a frame, so a camera
# that stays silent is opened again at this smaller size.
USB_FALLBACK_SIZE = (1280, 720)
USB_WARMUP_FRAMES = 10   # the first frames after opening are dark while auto-exposure settles
USB_SILENT_READS = 3     # this many failed reads in a row at the start: the size doesn't work
USB_FLUSH_FRAMES = 3     # frames queued since the last photo are stale


def open_usb_camera(index: int):
    """Open USB camera `index` and let it settle. Returns (capture, last frame), or (None, None)
    if it doesn't open or sends no picture. Tries USB_SIZE first, then USB_FALLBACK_SIZE."""
    import cv2

    for size in (USB_SIZE, USB_FALLBACK_SIZE):
        capture = cv2.VideoCapture(index)
        if not capture.isOpened():
            capture.release()
            return None, None
        capture.set(cv2.CAP_PROP_FRAME_WIDTH, size[0])
        capture.set(cv2.CAP_PROP_FRAME_HEIGHT, size[1])
        frame = None
        for n in range(USB_WARMUP_FRAMES):
            ok, got = capture.read()
            frame = got if ok and got is not None else frame
            if frame is None and n + 1 >= USB_SILENT_READS:
                break
        if frame is not None:
            return capture, frame
        capture.release()
    return None, None


class OverheadCamera:
    def __init__(self, name: str, station=None) -> None:
        self.name = name
        self.station = station  # a StationClient, for real cameras read through RUA
        self._capture = None    # an open cv2.VideoCapture, for usb:N
        self._lock = threading.Lock()  # one reader of the capture at a time

    @classmethod
    def from_name(cls, name: str, station=None) -> "OverheadCamera":
        if name.startswith("usb:"):
            if not name[4:].isdigit():
                raise ValueError(f"'{name}': a USB camera is usb: and a number, like usb:1")
            return cls(name)
        if name != "sim" and station is None:
            raise ValueError("A real camera is read through the RUA station: pass the StationClient")
        return cls(name, station)

    async def jpeg(self) -> bytes:
        if self.name == "sim":
            return await asyncio.to_thread(lambda: urllib.request.urlopen(SIM_URL, timeout=10).read())
        if self.name.startswith("usb:"):
            return await asyncio.to_thread(self._usb_jpeg_locked)
        return (await self.station.camera_jpeg(self.name)).jpeg

    def _usb_jpeg_locked(self) -> bytes:
        """One photo at a time: OpenCV's Mac camera code crashes (segfault in grab) when two
        threads read the same capture at once, e.g. the hand page's preview and a before photo."""
        with self._lock:
            return self._usb_jpeg()

    def _usb_jpeg(self) -> bytes:
        """A photo from the USB camera. If the camera drops out (on a shared USB hub it can
        reset when the arm's motors switch on, and the Mac may then renumber the cameras), it
        is opened again, and if needed found again by the mat it sees."""
        import time

        for attempt in range(4):
            try:
                return self._usb_jpeg_once()
            except SystemExit:
                if attempt == 3:
                    raise
            self.close()
            time.sleep(1.5)
            if attempt >= 1:  # opening the same number again didn't help: look for the mat
                from showme.table import load_table
                found, _ = find_usb_camera(load_table())
                if found is not None and f"usb:{found}" != self.name:
                    print(f"[camera] the overhead camera came back as usb:{found} (was {self.name})", flush=True)
                    self.name = f"usb:{found}"
        raise SystemExit(f"{self.name} gave no picture")

    def _usb_jpeg_once(self) -> bytes:
        import cv2

        if self._capture is None:
            index = int(self.name[4:])
            capture, _ = open_usb_camera(index)
            if capture is None:
                raise SystemExit(
                    f"No picture from usb:{index}. Try usb:0 or usb:2, or run find-camera. On a Mac, allow camera "
                    "access for your terminal app in System Settings > Privacy & Security > Camera, then open a new "
                    "terminal. Is another app using the camera?")
            self._capture = capture
        for _ in range(USB_FLUSH_FRAMES):
            self._capture.grab()
        ok, frame = self._capture.read()
        if not ok or frame is None:
            raise SystemExit(f"{self.name} opened but gave no picture. Is another app using the camera?")
        ok, encoded = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 92])
        return encoded.tobytes()

    def close(self) -> None:
        if self._capture is not None:
            self._capture.release()
            self._capture = None

    async def rgb(self) -> np.ndarray:
        return np.array(Image.open(io.BytesIO(await self.jpeg())).convert("RGB"))


FIND_UP_TO = 6  # USB camera numbers tried by find_usb_camera


def find_usb_camera(table: dict, out: Path | None = None) -> tuple[int | None, list[dict]]:
    """Which USB camera is the overhead one? Tries usb:0 to usb:5 and counts the mat's markers
    in each picture: the overhead camera is the one that sees the mat. Saves a snapshot of each
    camera that answers into `out`, so a person can look. Returns (best number or None, what
    each camera showed). No station needed, and nothing is asked of the person."""
    import cv2

    from showme.table import find_markers

    seen = []
    for index in range(FIND_UP_TO):
        capture, frame = open_usb_camera(index)
        if capture is None:
            continue
        capture.release()
        try:
            markers = len(find_markers(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB), table))
        except ValueError:  # fewer than 2 markers in view
            markers = 0
        if out is not None:
            out.mkdir(parents=True, exist_ok=True)
            cv2.imwrite(str(out / f"camera_usb{index}.jpg"), frame)
        seen.append({"index": index, "markers": markers, "size": f"{frame.shape[1]}x{frame.shape[0]}"})
    with_mat = [c for c in seen if c["markers"] >= 2]
    best = max(with_mat, key=lambda c: c["markers"])["index"] if with_mat else None
    return best, seen
