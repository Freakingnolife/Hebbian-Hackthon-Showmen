# Option B: running the project from Google Antigravity

Option A is `./go.sh real` and our menu. Option B is the same project, operated by the
Antigravity agent: it runs our commands, relays the robot's questions and reads the shift
report. The code, the arm control (RUA) and the demo are the same, so Option A is always
the fallback: close Antigravity and run `./go.sh real`.

Use Option B only if the organisers require or score Antigravity.

**Status: prepared, not tested.** The skill file follows Antigravity's documented format
(`.agents/skills/<name>/SKILL.md`), but nobody has run it in Antigravity yet. The
10-minute test below is the real check.

## Before the day (one person, at home)

1. A Google AI Pro or Ultra subscription, Antigravity installed and signed in.
2. This repo set up as usual: `git pull && ./setup.sh`.
3. Open the `rua-practice` folder in Antigravity. It loads the project's skill from
   `.agents/skills/show-me-once/`.
4. **Don't install or run the Robotics plugin's SO-101 bring-up or calibration skills on
   this project.** They install LeRobot into the folder and can recalibrate the arm.
   Our skill tells the agent the same.

## The 10-minute test (simulator, no arm)

Type this in Antigravity:

> /show-me-once Start the simulator, teach the recorded demonstration with the odd part,
> then do the job. When the robot asks a question, ask me. At the end, summarise the
> shift report.

It passes if:
- the agent runs `./start.sh sorting`, `sim-demo`, then `agent`, and nothing else on the arm;
- it asks you about the blue-marked part and passes on your answer;
- it ends with the report: all parts sorted, both checks agree;
- it did not install packages, create a `.venv`, or show the Gemini key.

If it fails, note what it did and open an issue. Option A is unaffected.

## On the day

> /show-me-once Start the real arm, find the overhead camera, run the health check and the
> three one-time checks. Then wait: I will teach the job by hand.

Then teach by hand yourself (the agent starts the page, you show the job), and:

> Do the job. Relay the robot's questions to me. Summarise the shift report.

## If Antigravity changed something it shouldn't

- Packages: `./go.sh` puts the tested ones back at each start, or run `./setup.sh`.
- Arm recalibrated: stop and ask Hebbian staff to restore the arm's calibration.
- Arm won't start: close Antigravity's terminals (one program on the arm at a time), then `./go.sh real`.
