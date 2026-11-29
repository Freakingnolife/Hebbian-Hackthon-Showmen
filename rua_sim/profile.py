"""Find RUA's simulator profile by what it is, not by its name.

    uv run python -m rua_sim.profile          prints the simulator profile to pass to `rua serve`
    uv run python -m rua_sim.profile soft     writes and prints one with Hebbian's soft gripper

RUA has renamed its simulator profile three times (so101-socket, so101-sim,
so101-sim-only-no-real-arm). The profile is the one whose driver is "simulator", whatever it
is called, so this reads the installed profiles and looks for that.
"""

import sys
import sysconfig
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SOFT_ASSEMBLY = "so101-soft-gripper-camera-assembly"
SOFT_NAME = "so101-sim-soft-gripper"  # ours: the simulator with the soft gripper


def profile_folders() -> list[Path]:
    roots = (REPO / ".venv", Path(sysconfig.get_path("data")), Path(sys.prefix))
    return [f for root in roots for name in ("hebbian-rua", "hebbian-robot-use")
            if (f := root / "share" / name / "profiles").is_dir()]


def profiles() -> dict[str, dict]:
    found: dict[str, dict] = {}
    for folder in profile_folders():
        for path in sorted(folder.glob("*.toml")):
            found.setdefault(path.stem, tomllib.loads(path.read_text()))
    return found


def driver(name: str, known: dict[str, dict] | None = None) -> str | None:
    """A profile's driver, following what it extends."""
    known = profiles() if known is None else known
    profile = known.get(name)
    if profile is None:
        return None
    if "driver" in profile:
        return profile["driver"]
    parents = profile.get("extends", [])
    for parent in [parents] if isinstance(parents, str) else parents:
        if (found := driver(parent, known)) is not None:
            return found
    return None


def simulator_profile() -> str:
    known = profiles()
    sims = [name for name, p in known.items() if p.get("driver") == "simulator"]
    if not sims:
        raise SystemExit("Can't find a simulator profile in hebbian-rua (none has driver = \"simulator\"). "
                         "Run ./setup.sh, then ./studies/rua_check.sh.")
    return sorted(sims, key=len)[0]


def is_simulator(robot: str | None) -> bool:
    """Is the station's robot a simulator? (its profile's driver, or our soft-gripper simulator)"""
    return robot == SOFT_NAME or driver(str(robot)) == "simulator"


def soft_gripper_profile(folder: Path) -> Path:
    """Write the simulator profile with the soft gripper into folder; returns its path."""
    path = folder / f"{SOFT_NAME}.toml"
    path.write_text("# The simulator with Hebbian's soft (TPU) gripper and wrist camera, so the station plans\n"
                    "# with that gripper's tool point. Written by rua_sim/profile.py for SIM_GRIPPER=soft.\n"
                    f'extends = ["{simulator_profile()}", "{SOFT_ASSEMBLY}"]\nname = "{SOFT_NAME}"\n')
    return path


if __name__ == "__main__":
    if sys.argv[1:] == ["soft"]:
        out = REPO / "logs"
        out.mkdir(exist_ok=True)
        print(soft_gripper_profile(out))
    else:
        print(simulator_profile())
