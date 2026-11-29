"""Find the SO-101 model that hebbian-rua installs, on any OS and install layout."""

import os
import platform
import sys
import sysconfig
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


URDFS = {"stock": "robot.urdf", "soft-gripper-camera": "robot-soft-gripper-camera.urdf"}


def robot_urdf(gripper: str = "stock") -> Path:
    """The SO-101 URDF bundled with hebbian-rua (meshes sit beside it), with the stock jaws
    or Hebbian's soft gripper and wrist camera."""
    # RUA up to 0.1.5 installs its files under share/hebbian-robot-use; its next release
    # renames that folder to share/hebbian-rua. Look for both.
    candidates = [
        root / "share" / name / "robots/so101" / URDFS[gripper]
        for root in (REPO / ".venv", Path(sysconfig.get_path("data")), Path(sys.prefix))
        for name in ("hebbian-rua", "hebbian-robot-use")
    ]
    for path in candidates:
        if path.is_file():
            return path
    raise SystemExit(
        "Can't find the SO-101 model from hebbian-rua. Run from the rua-practice folder "
        "with `uv run` so the project's .venv is used (run `uv sync` once first)."
    )


def choose_gl_backend() -> None:
    """Off-screen rendering: Apple's OpenGL on a Mac, EGL on Linux/WSL."""
    if platform.system() == "Darwin":
        os.environ.setdefault("MUJOCO_GL", "cgl")
    else:
        os.environ.setdefault("MUJOCO_GL", "egl")  # try MUJOCO_GL=osmesa if EGL fails
