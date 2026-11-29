"""Is the plugged-in SO-101 registered on this computer? (arm-check; also part of doctor and ./go.sh real)

RUA 0.1.5 drives a real arm only if this computer holds that arm's setup files: a folder
named after the arm's USB serial number, holding setup.toml and calibration.json, in RUA's
arms folder (~/.config/so101-setup/arms/ from 0.1.8; it has moved before, so this takes the
folder from RUA's own message). Without them the station refuses to start with
"No registered SO-101 controller". This asks RUA's own `rua so101-discover`, which reads
USB metadata only: it never opens the arm's port or changes torque.
"""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

OLD_CONFIGS = "~/.config/rua/so101-arm-configs/arms/"  # where RUA up to 0.1.7 reads them; it moved in 0.1.8


def ask_staff(folder: str) -> str:
    return (f"Ask Hebbian staff for this arm's setup folder (named after its USB serial, holding setup.toml and "
            f"calibration.json) and copy it into {folder}, or ask them to run `so101 setup` on this computer. "
            "Don't calibrate the arm yourself.")


def _configs_from(stderr: str) -> str | None:
    """The folder RUA says it reads the arms' setup files from, taken from its own message."""
    match = re.search(r"Cannot read SO-101 configs at (\S+?)[;,\s]", stderr + " ")
    return match.group(1).rstrip("/") + "/" if match else None


def _default_configs() -> str:
    """Where this RUA reads the arms' setup files when it doesn't say: the folder set in the
    environment, else the default of this RUA (0.1.8 on ships the `so101` setup command)."""
    for variable in ("SO101_SETUP_DIRECTORY", "HEBBIAN_SO101_CONFIG_DIRECTORY"):
        if os.environ.get(variable):
            return os.environ[variable].rstrip("/") + "/arms/"
    return "~/.config/so101-setup/arms/" if Path(sys.executable).with_name("so101").exists() else OLD_CONFIGS


def _rua() -> str | None:
    beside = Path(sys.executable).with_name("rua")  # the rua installed with this project's packages
    return str(beside) if beside.exists() else shutil.which("rua")


def check() -> tuple[bool, list[str]]:
    """(ready, lines to show). ready = exactly one plugged-in arm is registered here."""
    rua = _rua()
    if rua is None:
        return False, ["can't find RUA's `rua` command: run ./setup.sh"]
    try:
        run = subprocess.run([rua, "so101-discover"], capture_output=True, text=True, timeout=20, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        return False, [f"`rua so101-discover` didn't run: {error}"]
    if run.returncode != 0 or "Cannot read SO-101 configs" in run.stderr:
        if "Cannot read SO-101 configs" in run.stderr:
            return False, ["this computer has no SO-101 setup files, so the station can't drive the arm",
                           ask_staff(_configs_from(run.stderr) or _default_configs())]
        if "unrecognized subcommand" in run.stderr:
            return True, ["this RUA has no `so101-discover` (before 0.1.5): arm setup not checked"]
        return False, [f"`rua so101-discover` failed: {run.stderr.strip().splitlines()[0] if run.stderr.strip() else '?'}"]
    try:
        found = json.loads(run.stdout or "[]")
    except json.JSONDecodeError:
        return False, ["couldn't read what `rua so101-discover` printed"]
    registered = [m for m in found if m.get("status") == "registered"]
    others = [m for m in found if m.get("status") != "registered"]
    if len(registered) == 1:
        c = registered[0].get("controller", {})
        return True, [f"arm registered: USB serial {c.get('serial')} on {c.get('port')}"]
    if len(registered) > 1:
        serials = ", ".join(str(m.get("controller", {}).get("serial")) for m in registered)
        return False, [f"{len(registered)} registered arms are plugged in ({serials}): unplug all but one"]
    seen = [f"{m.get('controller', {}).get('serial') or m.get('serial') or '?'} "
            f"({m.get('controller', {}).get('port') or m.get('port') or ', '.join(m.get('ports', []))}, {m.get('status')})"
            for m in others]
    lines = ["no registered arm is plugged in"]
    lines.append("USB devices seen: " + ("; ".join(seen) if seen else "none (is the arm plugged in and powered?)"))
    folders = {str(Path(m["directory"]).parent) + "/" for m in found if m.get("directory")}
    folder = next(iter(folders), _default_configs())
    lines.append("If the arm is plugged in, its serial is one of those (the camera and hub show up too). " + ask_staff(folder))
    return False, lines


def main() -> int:
    ready, lines = check()
    print(("OK    " if ready else "FIX   ") + lines[0])
    for line in lines[1:]:
        print("      " + line)
    return 0 if ready else 1
