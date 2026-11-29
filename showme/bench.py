"""eval: run the agent on many random versions of the sorting job and score it, hands-off.

    ./start.sh sorting
    uv run python show_me_once.py eval --runs 20            (the model set in .env)
    uv run python show_me_once.py eval --runs 5 --fake-brain (checks the bench itself)

Once: one demonstration is recorded (a plain part to the OK area, a red-marked part to the
tray). Then for every run the judge sets a new random table: two or three parts at random
spots, sometimes the blue-marked part the robot has never seen, the tray nudged a little. A
simulated person answers the agent's questions ("the reject tray"). The simulator knows where
every part really is, so each run is scored exactly: success means every part ended where the
rule says. The report (records/eval-<time>/report.md) lists every run, and each failed run
keeps its photos and the model's code for debugging.

A real model makes about 5 to 10 calls per run, so use the Spark (no daily limit) for big runs.
"""

from __future__ import annotations

import json
import random
import time
from datetime import datetime
from pathlib import Path

from showme.agent import run_job
from showme.calibrate_arm import _sim
from showme.table import load_table, new_part_spots, ok_slots, tray_slots

EXPECTED = {None: "ok", "red": "tray", "blue": "tray"}  # the rule; the simulated person sends blue to the tray
SIMULATED_ANSWER = "Put it in the reject tray."


def _random_table(rng: random.Random, with_odd: bool) -> list[tuple[str, float, float]]:
    """Clear the table, keep the demonstration's two parts in their places, put new parts down."""
    state = _sim("/state")
    names = list(state["blocks"])
    for i, name in enumerate(names):
        _sim("/move", {"name": name, "x": 1.5, "y": 0.3 * i})
    (tx, ty) = load_table()["tray"]["xy"]  # a person puts the tray on its outline, a few mm off
    _sim("/move", {"name": "tray", "x": tx + rng.uniform(-0.005, 0.005), "y": ty + rng.uniform(-0.005, 0.005)})
    ok = ok_slots()[0]
    _sim("/move", {"name": "good1", "x": ok[0], "y": ok[1]})
    tray = tray_slots(_sim("/state")["tray"])[0]
    _sim("/move", {"name": "reject1", "x": tray[0], "y": tray[1]})
    kinds = [rng.choice(["good2", "reject2"]), "odd"] if with_odd else ["good2", "reject2"]
    rng.shuffle(kinds)  # which kind lies where changes, so position alone never tells the answer
    spots = new_part_spots()
    placed = []
    for name, (x, y) in zip(kinds, spots):
        x, y = x + rng.uniform(-0.006, 0.006), y + rng.uniform(-0.005, 0.005)  # inside the dashed area
        _sim("/move", {"name": name, "x": round(x, 4), "y": round(y, 4)})
        placed.append((name, round(x, 4), round(y, 4)))
    return placed


def _score(events_before: int = 0) -> tuple[bool, list[str]]:
    state = _sim("/state")
    wrong = [f"the gripper would hit {e['what']} near ({e['at'][0]}, {e['at'][1]})"
             for e in state["events"][events_before:] if e.get("event") == "jaw_hit"]
    for name, block in state["blocks"].items():
        if not block["on_table"]:
            continue
        where = "ok" if block["in_ok"] else "tray" if block["in_tray"] else "loose"
        if where != EXPECTED[block["mark"]]:
            wrong.append(f"{name} ({block['mark'] or 'plain'}) is {where}, should be {EXPECTED[block['mark']]}")
    return not wrong, wrong


async def run_bench(runs: int, fake: bool, max_turns: int, seed: int, odd_every: int) -> None:
    from show_me_once import RECORDS, sim_demo
    if _sim("/state").get("scene") != "sorting":
        raise SystemExit("Start the sorting simulator first: ./start.sh sorting")
    rng = random.Random(seed)
    await sim_demo(odd=False)
    record = RECORDS / (RECORDS / "latest.txt").read_text().strip()
    out = RECORDS / f"eval-{datetime.now().strftime('%m%d-%H%M%S')}"
    out.mkdir(parents=True)
    rows, started = [], time.monotonic()
    for n in range(1, runs + 1):
        placed = _random_table(rng, with_odd=odd_every > 0 and n % odd_every == 0)
        events_before = len(_sim("/state")["events"])
        print(f"\n===== run {n}/{runs}: " + ", ".join(f"{p[0]} at ({p[1]}, {p[2]})" for p in placed), flush=True)
        try:
            summary = await run_job(record, "sim", fake=fake, max_turns=max_turns,
                                    ask_human=lambda q: SIMULATED_ANSWER, page=False)
            error = ""
        except Exception as exc:  # a crash is a failed run, not the end of the bench
            summary, error = {"finished": False, "turns": 0}, f"{type(exc).__name__}: {exc}"
        ok, wrong = _score(events_before)
        rows.append({"run": n, "success": ok, "placed": placed, "wrong": wrong, "error": error, **summary})
        print(f"===== run {n}: {'SUCCESS' if ok else 'FAILED'} {'; '.join(wrong)} {error}", flush=True)
        (out / "runs.json").write_text(json.dumps(rows, indent=2))
    _write_report(out, rows, fake, record, time.monotonic() - started)


def _write_report(out: Path, rows: list[dict], fake: bool, record: Path, seconds: float) -> None:
    wins = sum(r["success"] for r in rows)
    model = rows[0].get("model", "?") if rows else "?"
    lines = [f"# Agent test bench: {wins} of {len(rows)} runs succeeded ({100 * wins / max(1, len(rows)):.0f}%)",
             "", f"Model: {model}{' (scripted stand-in)' if fake else ''}. Demonstration: records/{record.name}. "
             f"Total time {seconds / 60:.1f} min.", "",
             "| Run | Result | Steps | Grabs | Misses | Questions | Seconds | What went wrong |",
             "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for r in rows:
        why = "; ".join(r["wrong"]) or r["error"] or ("" if r["success"] else "did not finish")
        lines.append(f"| {r['run']} | {'success' if r['success'] else '**failed**'} | {r.get('turns', '')} | "
                     f"{r.get('picks', '')} | {r.get('misses', '')} | {r.get('questions', '')} | "
                     f"{r.get('seconds', '')} | {why} |")
    lines += ["", "Each run's photos, code and actions are in the demonstration's folder "
              f"(records/{record.name}/agent_*), in run order."]
    (out / "report.md").write_text("\n".join(lines) + "\n")
    print(f"\n{wins} of {len(rows)} runs succeeded. Report: {out / 'report.md'}")
