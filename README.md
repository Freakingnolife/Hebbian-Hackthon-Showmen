<p align="center">
  <img alt="A simulated SO-101 arm sorting parts: a red-marked reject goes into the tray on the printed A3 mat" src="./media/readme/hero.jpg" width="460px">
</p>

<h1 align="center">Show me once (SMO)</h1>

<p align="center"><b>Teach a robot a job in 10 seconds, with no code. Sort a few parts with your own hands, once; a Gemini 4 agent works out the rule, shows its plan, does the job, and asks when it meets something new. You answer by pointing.</b></p>

<div align="center">

[![Hebbian RUA SDK](https://img.shields.io/badge/Hebbian-RUA%20SDK%200.1.8-6f42c1)](https://github.com/Hebbian-Robotics/rua)
[![Gemini 4](https://img.shields.io/badge/Google-Gemini%204-4285F4?logo=googlegemini&logoColor=white)](https://ai.google.dev)
[![SO-101](https://img.shields.io/badge/arm-SO--101-FFD21E)](https://huggingface.co/docs/lerobot/so101)
[![MuJoCo](https://img.shields.io/badge/sim-MuJoCo%204-1f6feb)](https://mujoco.org)
[![Python 3.12](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/downloads/)
[![Platforms](https://img.shields.io/badge/runs%20on-macOS%20%7C%20Linux%20%7C%20Windows%20(WSL2)-555)](#quick-start)

</div>

Built for the **Hebbian × Google DeepMind Robot Use Agent hackathon** (Singapore, 29 Nov 2026).

> **The goal: teach a robot a job in 10 seconds.** A small workshop or warehouse can't afford a robot programmer. A worker shows the arm a job once, with their own hands, for example sorting good parts from rejects. A Gemini 4 agent then does the job on its own, adapts when things move, and asks *"can you show me?"* when it meets something new. See [Where we're heading](#where-were-heading) for what is built and what is next.

## The concept: SMO v1

**Rule, not motion.** A classic robot replays recorded coordinates: move a part a little and it misses. SMO learns the *rule* behind a demonstration ("red marks go in the tray, plain parts on OK"), then takes a fresh photo before every pick and finds the parts wherever they are now. For a sorting job the rule lives in *what changed*: which kind of part ended up in which area. So the main way to teach is two photos: before and after you sort a few parts by hand.

**Knows what it doesn't know.** A part the demonstration never covered doesn't fit the rule, so the robot stops and asks instead of guessing. You answer by pointing: at the part, then at where it goes. A close-up of that part becomes a picture example in the rule ("parts like *this one* go in the tray"), which works even when the difference is hard to put into words. Every answer is kept with the skill: the next run already knows.

**Three tools, each doing what it does best:**

| | Does | Why this tool |
| --- | --- | --- |
| **Gemini 4** | Understands: writes the rule, recognises which part is which, decides each step | Knows the world already: no training for a new kind of part |
| **OpenCV** | Measures: the mat's markers (pixels to millimetres), each part's exact centre, the fingertip when you point | Precise and fast, but understands nothing |
| **Hebbian's RUA SDK** | Moves: plans every pose, checks it is reachable and safe before moving, drives the gripper | Every move of the arm goes through it |

**Where it sits.** Learning a task from a single demonstration is an active research field, one-shot imitation learning. SMO's take is practical: learn the job's *rule* with a general vision-language model and no training, ask when unsure, and learn from a point of the finger, on a low-cost open-source arm (SO-101) with safety checks on every move. Unlike an object detector such as YOLO, which finds only the kinds of object it was trained on, SMO recognises new parts straight away and understands what to do with them.

**v1 (this hackathon):** sorting parts on a printed mat, taught with photos, a phone video or by hand-mirroring, with ask-and-point; each job saved as a named skill that remembers your answers. [Next](#where-were-heading): learning from a correction during a run, several part sizes in one job, and a pause whenever a hand enters the work zone.

✋ **Show, don't program.** Show the job once: sort a few parts with your own hands while the overhead camera takes a photo before and after (the main way), film it on your phone and Gemini watches the clip, or have the arm mirror your hand live (pinch to grab, pinch again to drop).

🧠 **Learn the rule, not a recording.** Gemini 4 works out *why* you moved things ("plain parts go on the OK area, red-marked parts in the reject tray"), so the robot can sort parts it has never seen in places they have never been.

🤖 **An agent does the job.** Gemini 4 Hydrogen writes each step as a short Python cell against tested robot skills, sees the result and the newest photo, and carries on until the job is done.

🗺️ **Shows its plan before it moves.** Every pick and place is drawn on the photo first; the arm refuses anything it didn't show. Add `--approve-plans` and a person says yes before each plan runs.

🗣️ **Explain as you show.** Say it while you do it ("red marks are rejects"): the hand page hears you, a phone video carries your voice, and Gemini treats your words as the strongest clue to the rule.

🖥️ **A big-screen view for the room.** http://127.0.0.1:8811/stage shows the run in everyday words: the job as taught, what it's doing now, a step timeline, live counters, the plan picture, and the robot's question as a big banner with an answer box. The agent page (`/agent`) keeps the code view for the team. To show it on other laptops on the same Wi-Fi, start the job with `SMO_SHARE=1` in front (e.g. `SMO_SHARE=1 uv run python show_me_once.py agent --camera sim`): it prints `teammates on the same Wi-Fi: http://<this laptop>:8811/stage`, and the live arm picture comes through too. Anyone with that link can also type an answer to the robot's question.

📋 **Hands over a shift report, with two independent checks.** When the job ends, a one-page report: parts to the OK area and elsewhere, misses, the questions it asked and the answers, time taken, the table before and after, and every plan it showed. Our code counts where every part went; separately, Gemini looks at a fresh photo of the table and says whether the job is done. The report shows both and flags it when they disagree. It opens from the agent page and is saved as `report.html`.

🙋 **Asks when unsure, and you point.** A part it has never seen? It asks *"can you show me?"*, by voice or on screen. Type the answer, or point on the mat: at the part, then at where it goes. A close-up of the part becomes a picture example in the rule.

✅ **Checks its own work.** A grip check notices when the jaws closed on nothing, and a photo after every placement shows where the part really landed.

🛡️ **Safe by design.** Every move goes through Hebbian's RUA SDK with reach checks, a fixed work zone and a parked pose that keeps the camera's view clear. A printed ArUco mat turns camera pixels into table positions to the millimetre.

🔊 **Optional voice.** The robot can narrate what it's doing and take "start" / "stop" by voice while your hand is busy.

## Demo

<p align="center">
  <img alt="The sorting job in the simulator: the arm shows its plan, sorts green parts, asks about the blue-marked part it has never seen, and finishes with every part sorted" src="./media/readme/demo.gif" width="720px">
  <br><sub>The sorting job in the simulator, with the parts as we print them. The real arm is filmed on the day.</sub>
</p>

## How it works

<p align="center">
  <img alt="Show, understand, find, do and check" src="./media/readme/how_it_works.svg" width="900px">
</p>

1. **Show.** Three ways, all about one minute:
   - **With photos (recommended):** the overhead camera watches the mat. You sort a few parts into OK and the tray with your own hands; it takes BEFORE (the last still picture before anything moved) and AFTER (once the mat has been still for 2 seconds). OpenCV rings every place that changed, each "taken from" or "put down". No arm movement, no video upload, no hand tracking.
   - **By hand:** the browser tracks your hand with MediaPipe and streams it to the arm through RUA about 10 times a second; each pinch is logged with where it happened, with an overhead photo before and after.
   - **By phone video:** film the job and Gemini watches the clip.
2. **Understand.** Gemini 4 Carbon gets the demonstration: before and after photos with every grab and drop marked, plus a close-up of each grabbed part; or the video. For a video it watches at 5 frames a second in agentic mode, with sharp stills from the moments the hand paused (usually a grab or a put-down). It lists every move with its time first, then writes the rule, then checks that the rule explains every move, and rewrites it if not.
3. **Plan.** The agent takes an overhead photo; Gemini 4 Hydrogen points at the parts, OpenCV finds each part's exact centre around that point (the mat is printed in greys, so parts stand out), and the mat's four ArUco markers turn pixels into table positions, with a correction for each part's height. The plan is drawn on the photo and shown before anything moves.
4. **Do and check.** RUA picks with the gripper pointing straight down and places each part in a free spot, with a grip check after every close and a photo after every placement. Anything new or unclear, the agent asks the person, who can type the answer or **point**: at the part, then at where it goes. OpenCV finds the fingertip on the overhead camera (by colour, so shadows don't count), and a close-up of the part goes to Gemini as the example of that kind of part.

### Where Gemini 4 and the RUA SDK are used

| Step | Gemini 4 | Hebbian's RUA SDK |
| --- | --- | --- |
| Learn the job from photos, a hand demonstration or a phone video | Gemini 4 Hydrogen works out the rule from the photos in its first step (the video: Gemini 4 Carbon) | Holds the arm still while hands are on the mat; streams the hand-mirrored moves |
| Find parts in the overhead photo | Gemini 4 Hydrogen points at them | Reads the overhead camera |
| Do the job | Gemini 4 Hydrogen writes each step as a short Python cell | Every move: reach checks, pose previews, the lease, the gripper |
| Show the plan before moving | Gemini 4 Hydrogen lists every pick and place | |
| Check its own work and ask when unsure | Gemini 4 Hydrogen | Grip check after every close |
| Second opinion when the job ends | Gemini 4 Carbon looks at the final photo | Parks the arm out of view |

If an API key can't use Hydrogen or Carbon, the code falls back to Gemini 4 Argon by itself (`showme/models.py`).

## Quick start

Runs fully in simulation: no arm needed. You need a Mac with Apple silicon, Linux x86-64, or Windows with Ubuntu 24.04 in WSL2 (run the commands in the Ubuntu terminal and open the pages in your Windows browser).

```bash
git clone https://github.com/Espivc/rua-practice.git
cd rua-practice
./setup.sh      # once: installs everything, asks for your Gemini key (typing is hidden), checks the setup
./go.sh         # every session: starts the simulator and shows a menu
```

`./go.sh` is the whole session in one terminal: it starts the RUA station, opens the pages in your browser, and offers a menu (teach with photos, teach by hand, teach by phone video, do the job, health check). No key yet? Press Enter at the key question: the simulator runs with a stand-in for Gemini. Get a free key at https://aistudio.google.com and add it later with `./setup.sh key`.

**Named skills: show once, run any time.** Every job you show can be saved as a skill, and run again by name:

```bash
./show.sh sort-rejects        # teach: sort a few parts by hand between BEFORE and AFTER, saved as "sort-rejects"
./run.sh sort-rejects         # do it, as often as you like (in the simulator, new parts are put out each run)
./run.sh                      # list the saved skills
./show.sh sort-rejects real   # the same on the real arm (./run.sh sort-rejects real to run it)
```

While it does a skill, every question it asks and your answer, typed or pointed, is kept with that skill (with a close-up of the part you pointed at). The next time it runs the skill it already knows, and doesn't ask again. The `./go.sh` menu offers the same: name the teaching after **t**, and pick a skill at **j**. `./show.sh` and `./run.sh` reuse a station that's already running.

**On the real arm:** plug in the arm and the overhead webcam, lay the mat under the camera, and run `./go.sh real`. It finds the overhead camera by itself (the one that sees the mat's markers), starts the station, runs the health check, and the menu adds the three one-time checks in order: camera and mat, where the arm stands, grip check.

<details>
<summary><b>The single commands behind the menu</b></summary>

Start the station yourself with `./start.sh show` (wait for READY, then open http://127.0.0.1:8800/live). Then, in a second terminal:

| Step | Command | What you should see |
| --- | --- | --- |
| 1. Camera check | `uv run python show_me_once.py calibrate` | `records/calibration.jpg`: yellow squares on the 4 markers, a blue outline around the work zone |
| 2. Pick test | `uv run python show_me_once.py pick-test` | The arm puts all 3 blocks in the tray |
| 3. Show | `uv run python show_me_once.py mirror` | Open http://127.0.0.1:8810/hand and show the task with your hand |
| 4. Understand | `uv run python show_me_once.py understand` | `Task: Put the purple block in the blue tray` |
| 5. Repeat | `uv run python show_me_once.py do` | The arm repeats the task; `done: True` |

**Agent:** `uv run python show_me_once.py agent` lets an AI model do the job itself by writing short Python cells against our tested skills (look, pick, place, ask the human, done). Watch it, and answer its questions by typing or speaking, at http://127.0.0.1:8811/agent. Every run is saved in the Show record's folder. Before the arm moves, the agent draws its plan on the photo (green circle: pick, blue square: place) and shows it on that page; any pick or place it didn't show first is refused. Add `--approve-plans` to make it wait for your OK on each plan. Models: fast steps use Gemini 4 Hydrogen and working out the job uses Gemini 4 Carbon, falling back to Gemini 4 Argon if your key can't use them (change them in `.env`, see `.env.example`; OpenRouter or your own server also work); `--fake-brain` runs a scripted stand-in with no model at all.

**The sorting job:** `./start.sh sorting`, then `uv run python show_me_once.py sim-demo` (add `--said "red marks are rejects"` to include a spoken explanation) (records a demonstration without a hand and plays judge; add `--odd` for a part the robot has never seen), then `agent`.

**Teach by video instead:** `uv run python show_me_once.py understand --video clip.mp4` lets Gemini watch a short phone clip of the job and write the rule; then run `agent`. Needs a Gemini key.

**Test the vision without the arm:** put the printed mat under a USB webcam with a few objects on it, then run `uv run python show_me_once.py vision-test --camera usb:1` (on a Mac, `usb:0` is usually the built-in camera). Gemini lists every object; you get each one's position on the table, whether the arm can reach and grip it, and a marked photo in `records/vision-<time>/`. Put one object in the middle of the OK square to measure the error in millimetres; add `--runs 3` to see how steady it is. Needs a Gemini key. No A3 printer? Print `mat_A4_practice.pdf` on A4 at 100% and add `--practice-mat`: same markers and an OK square, for camera tests only (the arm needs the A3 mat).

**Try teaching with photos and pointing at home (camera only, no arm, no key):** with the practice mat under the webcam, `uv run python show_me_once.py teach-photos --camera usb:0 --practice-mat` watches the mat: move a few objects with your hands, take your hands away, and after 2 seconds of stillness it saves `records/teach_preview.jpg` with BEFORE and AFTER and every change ringed. `uv run python show_me_once.py point-test --camera usb:0 --practice-mat` prints where you point: hold one finger still for a second.

**Make the 1-minute demo video:** drop your clips into `film/` with the names in `video_shots.json` (`1_show.mp4`, `3_plan.jpg`, ...), add `film/voiceover.m4a` if you have one, then run `uv run python show_me_once.py make-video`. It builds `records/demo.mp4` (60 s, 1080p, captions and title cards) in under a minute; a missing clip becomes a placeholder. `record-sim --out film/4_do.mp4 --seconds 30` records simulator footage; then set `corner_note` to `"Simulator"` in `video_shots.json` so the video says so.

No Gemini key yet? Add `--fake-gemini` to steps 4 and 5: a colour detector stands in so you can test everything else. Only one command can drive the arm at a time, so stop the previous one with Ctrl+C.

</details>

<details>
<summary><b>Showing a task with your hand (mirror mode)</b></summary>

1. Open http://127.0.0.1:8810/hand in Chrome or Edge and allow the camera.
2. Press **Start show** (or tick **Voice** and say "start"). The arm parks and the "before" photo is taken.
3. Hold one hand up to the webcam. The gripper follows it: left and right are left and right; raising your hand moves the gripper away from the base.
4. Hold the gripper over a block and **pinch** your thumb and index finger to grab it. Move to the tray and pinch again to drop it. A pinch over empty table just reopens the gripper ("missed"); it is not recorded, so try again as often as you like. The robot learns from your last grab and drop.
5. Press **Stop show** (or say "stop"). The "after" photo and the Show record are saved in `records/`.

</details>

<details>
<summary><b>Playing the judge: change the scene before step 5</b></summary>

```bash
curl -X POST 127.0.0.1:8800/reset                                         # everything back to the start
curl -X POST 127.0.0.1:8800/move -d '{"name":"purple","x":0.15,"y":0.06}'  # move a block
curl -X POST 127.0.0.1:8800/move -d '{"name":"tray","x":0.17,"y":-0.06}'   # move the tray
```

Keep block and tray centres inside the work zone: x 0.10 to 0.25 m, y −0.17 to 0.17 m, and 0.14 to 0.24 m from the base (the grey half-ring on the mat).

</details>

## Hardware for the real arm

The organisers provide the SO-101 arm. We bring an overhead USB webcam on a boom stand, the printed A3 mat, and 3D-printed parts: green 4 cm cubes, two with a red mark (rejects), one with a blue mark (the part the robot has never seen), and a blue reject tray. The mat has three areas in a row: NEW PARTS, OK and REJECT TRAY; the robot picks only from NEW PARTS, where the open gripper has room. The simulator draws the parts and the layout from the same numbers, so the pictures here match the real table. The marks are printed with a colour change, so there are no stickers.

**The bill of materials: [docs/BOM.pdf](docs/BOM.pdf). The STL files, how to print the colour marks, and a to-scale drawing of the mat: [docs/HARDWARE.md](docs/HARDWARE.md).** Rules, schedule and how we use the hackathon's resources: [docs/HACKATHON.md](docs/HACKATHON.md).

## The printed mat

<p align="center">
  <img alt="The A3 mat: four ArUco markers, the work zone with the NEW PARTS and OK areas, and the arm's base outline" src="./media/readme/mat.png" width="560px">
</p>

`mat_A3.pdf` is the real-world twin of the simulator's mat: the simulator textures its table with the very same image. Print it in black and white on A3 at 100% (the bar must measure 10 cm), tape it flat and stand the arm's base on the dashed outline. The work zone and the four markers are then exactly where `table.json` says, so nothing needs measuring. The camera needs only 2 of the 4 markers, so the arm may hide some. Regenerate the mat with `uv run python print_mat.py` if `table.json` changes.

**First, the arm must be registered on your computer.** RUA drives a real SO-101 only if this computer holds that arm's setup files: a folder named after the arm's USB serial number, holding `setup.toml` and `calibration.json`, in RUA's arms folder (`~/.config/so101-setup/arms/` from RUA 0.1.8; `arm-check` prints the folder your RUA reads). Plug the arm in and run `uv run python show_me_once.py arm-check`: it says whether the arm is registered, and if not, which USB serials it sees. Ask Hebbian staff for the arm's folder (or to run `so101 setup` on your computer); never calibrate the organisers' arm yourself. `./go.sh real` runs this check first.

**Stock jaws or the soft gripper:** RUA models two grippers: the stock SO-101 jaws, and Hebbian's soft (TPU) gripper with a wrist camera. The code reads which one the station has and adjusts every grasp (the health check shows it). Both are tested in the simulator; to practise with the soft gripper, run `SIM_GRIPPER=soft ./go.sh`.

**On the real arm:** `./go.sh real` does this for you. By hand, in this order: start the station with `./start.sh real` (the arm plugged in by USB), find the camera with `find-camera` (prints for example `usb:1`), then `calibrate --camera usb:1` (camera sees the 4 markers), `calibrate-arm --camera usb:1` (below) and `grip-check --camera usb:1` (measures how far the gripper closes empty and on a part, and saves the threshold that spots missed grabs). To read the camera through the RUA station instead, start it as `./start.sh real 1` and use `--camera table`, or run `./go.sh real table 1`.

**Before the first real run, let the arm calibrate itself** (about 3 minutes): `uv run python show_me_once.py calibrate-arm --camera table`. Clear the work zone, put one part on the OK area when asked, and the arm picks and places it a few times while the overhead camera measures how far its base is off the printed outline. It shows the result and saves it to `table.json` (`arm_offset`) only if you confirm. Practise it in the simulator with a deliberately misplaced arm: `./start.sh sorting --arm-misplaced 0.008,-0.006`, then `uv run python show_me_once.py calibrate-arm`.

If your camera height differs from 62 cm, put it in `table.json` (`camera_height`).

<details>
<summary><b>Project layout</b></summary>

```
show_me_once.py      The command line: every step below (run it with --help for the list)
showme/
  agent.py           The agent: Gemini writes Python cells against robo (look, show_plan, pick_at,
                     place_at, ask_human, done); the agent page on :8811
  models.py          Which Gemini 4 model does which step (Hydrogen fast, Carbon deep, Argon fallback)
  skills.py          park, hover, pick_at, drop_at on top of Hebbian's RUA SDK, with reach and grip checks
  mirror.py          Mirror mode: hand → arm streaming, pinch to grab/drop, the Show record
  hand.html          Browser page: MediaPipe hand tracking, overhead view, optional voice
  gemini.py          Gemini 4: understand a demonstration or a video, point at objects, check results
  table.py           ArUco markers → pixel-to-table homography, with height correction; the OK spots
  camera.py          Overhead camera: the simulator, a real camera through RUA, or a USB webcam
  calibrate_arm.py   The arm measures where its base really stands
  grip_check.py      Sets the threshold that spots missed grabs on the real arm
  vision_test.py     No arm needed: how well Gemini finds real objects on the mat
  bench.py           Hands-off test bench: the agent on random tables in the simulator
  report.py          The shift report at the end of each job
  final_check.py     Gemini's own check of the final photo, shown next to our count
  keyframes.py       Sharp stills from a teaching video, where the hand pauses
  stage.py, stage.html  The big-screen view: the run in everyday words
  make_video.py      The 1-minute demo video from a folder of clips
  refine.py          Gemini says what, OpenCV finds exactly where: a part's centre to the millimetre
  doctor.py          Checks key, Gemini models, station, camera and markers before a session
show_sim.py          MuJoCo simulator: arm, mat, parts, tray, cameras, scene API on :8800
table.json           Table layout: the one source for the simulator, the code and the mat
print_mat.py         Makes mat_A3.pdf (and the A4 practice mat) from table.json
video_shots.json     The demo video's shot list
cad/                 STL files for the printed parts, made from table.json (make_stl.py)
docs/                Bill of materials (BOM.pdf), hardware and print guide (with a to-scale drawing); hackathon rules and resources; Option B (Antigravity)
media/readme/        README pictures; make_media.py re-takes them from a simulator run
.agents/, AGENTS.md  Instructions for AI coding agents (Antigravity) operating this project
setup.sh             Once: installs the packages, saves your Gemini key, checks the setup
go.sh                Every session: starts everything and shows a menu (simulator or real arm)
start.sh             Starts the RUA station with a simulator, or with the real arm
sim.py, press_test.py  An earlier practice task: pressing buttons on a pump panel
```

</details>

## Limitations

- **Small reach pointing down.** The SO-101 can only hover about 6 cm above the table, in a half-ring 14–24 cm from its base. That sets the work zone (the grey area on the mat) and the tray height.
- **Simplified grasping in the simulator.** A block sticks to the jaws when they close around it. Real printed cubes can slip, so the real arm still needs the grip check.
- **2D understanding.** Gemini reasons from a top-down photo; heights come from `table.json`, not from depth sensing.
- **One part size per job** for now: grip height, jaw opening and the camera's height correction all come from one part size in `table.json` (4 cm).

## Where we're heading

**Built and tested in the simulator:** teaching with photos (before and after you sort by hand), answering by pointing, hand-mirroring with pinch to grab, teaching by phone video, the agent loop (Gemini 4 writes each step against our tested skills), the plan drawn before every move, asking the person when unsure, the grip check, arm self-calibration, and a hands-off test bench (`eval`) that scores the agent on random tables.

**The demo job: sorting parts.** Show one good part onto the printed OK area and one marked part into the reject tray. The agent states the rule it learned and sorts the rest into free spots. When a judge adds a part it has never seen, it asks to be shown.

| Agent tool | What it does |
| --- | --- |
| `look` | Takes an overhead photo; pixels map to table positions through the mat's markers |
| `show_plan(moves)` | Draws every planned pick and place on the photo before anything moves |
| `pick_at(x, y)` | Picks up what is there; reports "missed" if the gripper closed on nothing |
| `place_at(x, y)` | Puts down what is held, then takes a photo to check where it landed |
| `ask_human(question)` | Asks the person, by voice or on the agent page; they can also answer by pointing on the mat |
| `done` | Ends the job when the photo shows it is finished |

**Next (v2):** results from the real arm; learning from a correction after a move ("no, that one goes here"), not only from answers to its questions; several part sizes in one job, so each object gets the right grip; the robot pausing whenever a hand enters the work zone; and practising the job in the simulator twin before the real arm moves.

## Troubleshooting

- **Not sure what's wrong?** Press `d` in the `./go.sh` menu, or run `uv run python show_me_once.py doctor` (add `--camera usb:1` or `--camera table`): it checks the key, which Gemini 4 models it can use, the station, the camera and the mat markers, and says how to fix each problem.
- **Gemini returns 403:** Google rejects API keys with no restriction. In AI Studio, add an API restriction to the key (Generative Language API).
- **"Only one program can move the arm at a time":** stop the other command with Ctrl+C, wait a few seconds, try again.
- **Something stuck:** run `./start.sh show` again; it restarts the station and the simulator.
- **After updating RUA, or on a new computer:** run `./studies/rua_check.sh`. Add `SIM_GRIPPER=soft` in front to check with the soft gripper. In about 5 minutes, in the simulator, it checks everything of ours that talks to RUA: reach, teaching by hand, pick and place, and the whole job.
- **Teaching by hand fails with "Extra inputs are not permitted" after updating RUA:** RUA 0.1.4 changed how the hand's moves are streamed to the arm. `git pull` first: the code now works with both.
- **Something breaks after updating RUA:** RUA changes often (it has renamed its simulator profile three times, moved its folders, and in 0.1.8 changed the gripper twist to radians and made the station need a new flag). `git pull` first: the code finds these by what they are, not by name, and is tested on RUA 0.1.5 and 0.1.8. Then run `./studies/rua_check.sh`: it names any step that fails.
- **Found a problem or have an idea?** Open an [issue](https://github.com/Espivc/rua-practice/issues/new/choose) and pick **Something went wrong** or **Idea or feedback**: the form asks for everything needed. Never paste keys or passwords.

## Acknowledgements

- [Hebbian Robotics](https://github.com/Hebbian-Robotics/rua) for the RUA SDK, and Google DeepMind for Gemini.
- [LeRobot](https://huggingface.co/docs/lerobot/so101) for the SO-101 arm.
- [PyRUA-Lean](https://github.com/DAGroup-PKU/PyRUA-Lean) (DAGroup-PKU, Apache-2.0) for the agent design: the model writes Python cells against a robot library instead of one tool call per move.
- [Microsoft's GPT-4V robot manipulation prompts](https://github.com/microsoft/GPT4Vision-Robot-Manipulation-Prompts) (MIT) for describing each demonstrated move before writing the rule; [MOTIQ](https://github.com/sirwinstontea/MOTIQ) for the idea of picking video stills by motion; the success detector in [Google DeepMind's Gemini Robotics SDK](https://github.com/google-deepmind/gemini-robotics-sdk) (Apache-2.0) for the guided questions in the final check; [Ekumen's GeminiRobotics-SO101](https://github.com/Ekumen-OS/GeminiRobotics-SO101) (Apache-2.0) for a reference on Gemini with the SO-101. The code here is our own.
- [goof-e](https://github.com/pjoshi30/goof-e), an open-source SO-101 desk robot, for the idea of a printed ArUco mat and practical lessons on real-arm calibration and gripping.
- [MediaPipe](https://ai.google.dev/edge/mediapipe) for hand tracking, and [MuJoCo](https://mujoco.org) for simulation.
