# The hackathon: rules, resources and how we use them

Hebbian × Google DeepMind Robot Use Agent hackathon, Sunday 29 November 2026, Lorong AI @ One-North, Singapore.
Participant HQ: https://hebbianrobotics.com/hackathon/hq/

## Rules that shape the project

- Teams of exactly 4, 18 and older. A valid ID may be required at check-in.
- Each team gets an SO-101 arm. Everything else (laptop, charger, props, tools, cameras) we bring: see [HARDWARE.md](HARDWARE.md).
- Every project must use Hebbian's RUA SDK and Google's Gemini 4.
- Submission by the 17:00 hard stop: a one-liner, a one-paragraph narrative, a 1-minute public YouTube video and a GitHub link. Other formats may be voided.
- Judging: innovation and creativity, reliability, X factor, style. The top 5 present live at 18:00 (3-minute pitch, 2-minute Q&A).

| Time | |
| --- | --- |
| 09:00 | Registration |
| 10:00 | Opening and rules briefing |
| 10:30 | Hacking starts |
| 13:00 | Lunch |
| 15:30 | Tea |
| 17:00 | Submission deadline (hard stop) |
| 18:00 | Live finals |
| 19:00 | Winners |

## The resources we were given, and how we use them

| Resource | How we use it |
| --- | --- |
| [Participant HQ](https://hebbianrobotics.com/hackathon/hq/) | Schedule, judging and submission format above. |
| [Hebbian RUA SDK](https://github.com/Hebbian-Robotics/rua) | Every arm move goes through it: the station, leases, reach checks, pose previews, the gripper, camera reads. We use release 0.1.8, pinned in `uv.lock`; the code also runs on 0.1.5. |
| [Gemini 4 Hydrogen for robotics](https://developers.googleblog.com/gemini-hydrogen-for-robotics/) | `gemini-4-hydrogen` runs the agent's steps and finds parts; `gemini-4-carbon` works out the job from a demonstration or a video; `gemini-4-argon` is the automatic fallback. |
| Google Antigravity Robotics plugin | Not used: see below. |

### Calling Gemini

Google now recommends its newer Interactions API, but the generateContent API "remains fully supported", and only generateContent takes the video settings we use (frames per second for teaching by video). So we stay on generateContent through the `google-genai` SDK.

`GEMINI_THINKING` in `.env` sets how long Gemini thinks before answering (minimal, low, medium, high; unset means the model's default, high). Google's own robotics skills use low for finding objects and high in clutter. If each agent step feels slow on the day, try `GEMINI_THINKING=low`.

### Google Antigravity and its Robotics plugin

Antigravity is Google's agentic coding environment; the Robotics plugin ([google-deepmind/robotics-antigravity-plugin](https://github.com/google-deepmind/robotics-antigravity-plugin), Apache-2.0) adds skills for arm bring-up, camera discovery, MuJoCo simulation and camera-guided control, with the SO-101 among the supported arms. It needs a paid Google AI Pro or Ultra subscription.

**Why we don't depend on it:**
- The hackathon requires the RUA SDK for the arm. The plugin's SO-101 skills drive the arm through LeRobot directly, so they would sit beside RUA, not replace it.
- What it automates we already have: `./go.sh real` finds the camera and walks through calibration, and `doctor` checks the setup. Our MuJoCo simulator and test bench run without a subscription.
- Our project's point is different: teaching by showing once, a plan shown before every move, asking when unsure, and two independent checks in the shift report.

**What it means for the day:** other teams with Antigravity can get an arm moving faster, so a plain pick-and-place demo will be common. Our edge has to be the teaching and the trust story, done reliably.

**What we took from it:** the `GEMINI_THINKING` setting above, and confirmation of our approach (Gemini points in 0–1000 image coordinates, a homography maps pixels to the table, flush stale camera frames before a photo).

### If someone on the team tries Antigravity

We keep two options ready: Option A is `./go.sh real`; Option B is Antigravity operating the same project ([OPTION_B.md](OPTION_B.md)), for use only if the organisers require or score it.

It won't break this project if these four rules are kept. Each one is a place where they meet:

1. **Never run its SO-101 bring-up or calibration skills on this folder.** The plugin's SO-101 setup runs `uv venv .venv` and installs LeRobot in the folder it is working in, which would replace our tested packages. To operate this project from Antigravity, use our own skill instead: see [OPTION_B.md](OPTION_B.md). If the packages get changed anyway, `./go.sh` puts the exact tested ones back each time it starts (`uv sync --locked`), or run `./setup.sh` again.
2. **Never recalibrate the arm.** The plugin reads the arm's calibration and only runs `lerobot-calibrate` if the motors look uncalibrated or someone asks it to. That tool writes new offsets into the motors themselves. RUA uses the arm's registered calibration, so after a recalibration its joint readings, our `calibrate-arm` result and every pick would be off. The organisers' arm is calibrated: if Antigravity says it isn't, stop and ask Hebbian staff. (The two use different calibration file names, `my_follower` and `so101_<serial>`, so the files themselves don't clash.)
3. **One program on the arm at a time.** Only one program can hold the arm's USB port. Stop Antigravity's control scripts before `./go.sh real`, and quit `./go.sh` (answer Y to stop the station) before Antigravity moves the arm. If the station won't start, this is the first thing `start.sh` suggests checking.
4. **Mind the Gemini quota.** Both use the same kind of key. An Antigravity agent looping in the background can use up the rate limit just as our demo runs: close it before a run that matters.

Nothing else clashes: it uses none of our network ports (8792, 8800, 8810, 8811) and doesn't touch `table.json`, `records/` or `.env`.

## Watch-outs before the day

- The RUA repository changes daily. `uv.lock` pins 0.1.3, so `./setup.sh` installs the version we tested. Don't upgrade unless Hebbian asks on the day; if they do, run `./go.sh` and the health check before anything else.
- Every Gemini step needs internet: bring a phone hotspot.
