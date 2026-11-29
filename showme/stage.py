"""The big-screen view ("mission control") for judges and an audience: http://127.0.0.1:8811/stage

The agent page shows code; this one shows the same run in everyday words: the job as taught,
what the robot is doing now, a timeline of steps ("Picked up a part", "Asked: ..."), live
counters, the plan or newest photo large, and the robot's question as a big banner.
"""

from __future__ import annotations

import re

from showme.report import count_places, in_ok_area

PICK = re.compile(r"^pick_at\((-?[\d.]+), (-?[\d.]+)\) -> (holding|missed)")
PLACE = re.compile(r"^place_at\((-?[\d.]+), (-?[\d.]+)\)$")
PLAN = re.compile(r"^show_plan -> plan (\d+): (.*)$")


def friendly_steps(log: list[str], table: dict) -> list[dict]:
    """The agent's log as short everyday steps, each with a kind for its icon."""
    steps: list[dict] = []
    for line in log:
        if line.startswith("look -> "):
            if not steps or steps[-1]["kind"] != "look":  # several looks in a row read as one
                steps.append({"kind": "look", "text": "Looked at the table"})
        elif m := PLAN.match(line):
            moves = m.group(2).count("->")
            steps.append({"kind": "plan", "text": f"Showed its plan: {moves} move{'s' if moves != 1 else ''}"})
        elif line.startswith("  plan answer: "):
            answer = line.removeprefix("  plan answer: ")
            ok = answer.strip().lower().startswith(("y", "ok", "go", "sure"))
            steps.append({"kind": "answer", "text": "Plan approved" if ok else f"Plan changed: {answer}"})
        elif m := PICK.match(line):
            steps.append({"kind": "pick", "text": "Picked up a part"} if m.group(3) == "holding"
                         else {"kind": "miss", "text": "Missed a grab: will look again"})
        elif m := PLACE.match(line):
            where = "on the OK area" if in_ok_area(float(m.group(1)), float(m.group(2)), table) else "in the tray"
            steps.append({"kind": "place", "text": f"Put it {where}"})
        elif line.startswith("ask_human: "):
            steps.append({"kind": "ask", "text": "Asked: " + line.removeprefix("ask_human: ")})
        elif line.startswith("  answer: "):
            steps.append({"kind": "answer", "text": "Answer: " + line.removeprefix("  answer: ")})
        elif "refused: not in the plan" in line:
            steps.append({"kind": "refuse", "text": "Refused a move it hadn't shown first"})
    return steps


def stage_status(page, table: dict, now: float) -> dict:
    log = list(page.robo.log) if page.robo else []
    stats = dict(page.robo.stats) if page.robo else {}
    to_ok, to_other = count_places(log, table)
    steps = friendly_steps(log, table)
    if page.question:
        doing = "Waiting for your answer"
    elif page.finished:
        doing = page.state
    elif "thinking" in page.state:
        doing = "Thinking about the next step"
    elif steps:
        doing = steps[-1]["text"]
    else:
        doing = "Starting"
    return {"job": page.job, "doing": doing, "steps": steps[-12:], "question": page.question,
            "finished": page.finished, "report": bool(page.report), "photo": page.photo_n,
            "live": "/live.jpg" if getattr(page, "live", "") else "",  # relayed by the agent page
            "seconds": round(now - page.started) if page.started else 0,
            "counts": {"ok": to_ok, "tray": to_other, "misses": stats.get("misses", 0),
                       "questions": stats.get("questions", 0), "plans": stats.get("plans", 0)}}
