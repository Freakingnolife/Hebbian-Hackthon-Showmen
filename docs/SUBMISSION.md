# Submission text

Ready to paste into the submission form on the day. Update the line marked *on the day* with what really happened on the real arm.

## One-liner about the team's background

The form asks about the **team**, not the project. Fill in the brackets on the day:

Four builders from [background 1], [background 2], [background 3] and [background 4], who wanted a robot anyone on a shop floor can teach.

## One-line pitch (for the YouTube description, and if the form has room)

Small workshops can't afford a robot programmer, so Show me once (SMO) lets anyone teach a robot arm a job in 10 seconds, with no code: show it once, and it does the rest.

## One-paragraph narrative

Today, getting a robot arm to do a new job takes a programmer, or hundreds of demonstrations to train a model. Show me once (SMO) works like teaching a new colleague. You sort a few parts with your own hands while an overhead camera takes a photo before and after. Gemini 4 compares the two and works out the rule, such as "red marks go in the reject tray, plain parts go in OK": what the parts look like and where each kind goes, not a recording of the motion. A Gemini 4 agent then does the job through Hebbian's RUA SDK: before every pick it takes a fresh photo, finds the parts wherever they are now (OpenCV turns pixels into millimetres using four printed markers), draws its plan on the photo before it moves, and checks its grip and its own work. When it meets a part it was never shown, it stops and asks "can you show me?", and you answer by pointing: at the part, then at where it goes. A close-up of that part becomes a picture example in the rule, and every job is saved as a named skill that keeps your answers, so you show it once and run it any time. Gemini understands, OpenCV measures, RUA moves, and nothing moves that wasn't planned and checked first. *On the day: one line on what ran on the real SO-101.*

## Links

- GitHub: https://github.com/Espivc/rua-practice (make it public before submitting)
- Video: the public YouTube link, 1 minute

## Backup video

If the real arm can't be filmed in time, `uv run python studies/film_backup.py` (with `./start.sh sorting` running) films the whole story in the simulator and builds `records/demo_simulator.mp4`, 58 seconds, marked "Simulator" in the corner of every clip.
