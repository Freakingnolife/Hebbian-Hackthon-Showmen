---
name: show-me-once
description: >-
  Operates the "Show me once" robot project in this repository: starts the
  Hebbian RUA station (simulator or the real SO-101 arm), teaches a sorting job
  from a hand demonstration or a phone video, runs the Gemini 4 agent that does
  the job, and reads the shift report. Use for any request to run, demo, test
  or check this project or its robot arm. Don't use other SO-101 bring-up or
  calibration skills in this repository.
---

# Show me once: how to run this project

This project teaches a robot arm a sorting job by showing it once, then a Gemini 4
agent does the job through Hebbian's RUA SDK. Everything is already built and tested.
Your job is to **operate** it with the commands below, not to rebuild it.

## Never do these

1. **Never calibrate the arm's motors** (`lerobot-calibrate`, writing motor EEPROM, any
   "SO-101 bring-up" or "SO-101 calibration" skill). The arm is calibrated for RUA;
   recalibrating makes every pick miss. If the arm seems uncalibrated, stop and tell the person.
2. **Never create or change the Python environment** (`uv venv`, `uv pip install`,
   `pip install`, installing LeRobot). The only allowed command is `uv sync --locked`.
3. **Never move the arm except through the commands below.** They go through the RUA
   station, which checks reach and safety. No direct serial or LeRobot control.
4. **Never print, read aloud or copy `.env`.** It holds the Gemini key. To check it,
   run the health check, which says only whether a key is set.
5. **One program on the arm at a time.** Stop a running step (Ctrl+C) before starting another.
6. Don't edit `table.json`, `uv.lock` or files in `showme/` unless the person asks for a code change.

## Commands

Run from the repository root. All are non-interactive unless marked.

| Goal | Command |
| --- | --- |
| Health check (key, models, station, camera, markers) | `uv run python show_me_once.py doctor --camera <CAM>` |
| Start the simulator | `./start.sh sorting` (wait for `READY`) |
| Start the real arm | `./start.sh real` (wait for `READY`) |
| Find the overhead camera | `uv run python show_me_once.py find-camera` (last line is e.g. `usb:1`) |
| Check the camera sees the mat | `uv run python show_me_once.py calibrate --camera <CAM>` |
| Measure where the arm stands (real arm, once per setup) | `uv run python show_me_once.py calibrate-arm --camera <CAM>` (asks the person to confirm) |
| Grip check (real arm, once per setup, one part on the OK area) | `uv run python show_me_once.py grip-check --camera <CAM>` (asks the person to confirm) |
| Teach: recorded demo (simulator only) | `uv run python show_me_once.py sim-demo --odd --said "red marks are rejects"` |
| Teach by phone video | `uv run python show_me_once.py understand --video <file.mp4>` |
| Teach by hand (**a person must do this**) | `uv run python show_me_once.py mirror --camera <CAM>`, person opens http://127.0.0.1:8810/hand; Ctrl+C after they press Stop show |
| Do the job | `uv run python show_me_once.py agent --camera <CAM>` |
| Do the job, person approves each plan | add `--approve-plans` |
| Score the agent hands-off (simulator) | `uv run python show_me_once.py eval --runs 4` |

`<CAM>` is `sim` in the simulator, or the `usb:N` that `find-camera` printed on the real arm.
No Gemini key? In the simulator add `--fake-gemini` (understand) and `--fake-brain` (agent, eval).

## While the job runs

- Big-screen view for people: http://127.0.0.1:8811/stage. Status as JSON:
  `curl -s 127.0.0.1:8811/stage-status`.
- Others watching from their own laptops (same Wi-Fi): put `SMO_SHARE=1` in front of the `agent`
  command and give them the `teammates on the same Wi-Fi: http://.../stage` link it prints.
- When the robot asks a question (`"question"` is not empty in the status), **ask the
  person and pass on their answer**; don't answer for them:
  `curl -s -X POST -H 'Content-Type: application/json' -d '{"text":"<their answer>"}' 127.0.0.1:8811/answer`
- When the job ends, the command prints `Shift report: <path>/report.html`. Open it or
  summarise `summary.json` next to it: parts placed, misses, questions, and whether our
  count and Gemini's own check of the final photo agree (`checks`).

## Typical runs

**Simulator, start to finish:** `./start.sh sorting` → `sim-demo --odd --said "red marks are rejects"`
→ `agent` → relay the robot's question to the person → report.

**Real arm:** `./start.sh real` → `find-camera` → `doctor --camera usb:N` → `calibrate` →
`calibrate-arm` → `grip-check` → teach (person by hand, or a video file) → `agent --camera usb:N`.

## If something fails

Run the health check first and follow its `->` hints. `NOT READY` from `start.sh` on the real
arm usually means another program holds the arm's USB port. More in `README.md`
(Troubleshooting) and `docs/HACKATHON.md`.
