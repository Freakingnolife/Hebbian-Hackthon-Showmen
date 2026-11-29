"""Checks teaching with photos and answering by pointing, end to end (simulator, about 2 minutes).

    ./start.sh sorting                      # in one terminal, wait for READY
    uv run python studies/point_check.py

1. A simulated hand sorts two parts between BEFORE and AFTER (teach-photos --simulate-hand);
   the judge then puts a reject and a part with a mark never seen before in NEW PARTS.
2. The job runs (stand-in brain). When the robot asks about the unknown part, nobody types:
   the simulated hand points at that part, then at the reject tray.
3. The record is saved as the skill point-check and run again on new parts, with nobody to
   answer: the robot must remember the pointed answer and not ask.
Passes if the answer came by pointing, every part ends where the rule and the answer say, and
the second run didn't ask.
"""

import asyncio
import json
import queue
import sys
import threading
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from showme.agent import run_job
from showme.library import record_of, save
from showme.table import load_table
from showme.teach_photos import deal_new_parts, teach_photos

SIM = "http://127.0.0.1:8800"


def call(path: str, body: dict | None = None) -> dict:
    request = urllib.request.Request(SIM + path, method="POST" if body is not None else "GET",
                                     data=json.dumps(body).encode() if body is not None else None)
    return json.load(urllib.request.urlopen(request, timeout=10))


async def main() -> int:
    call("/reset", {})
    record = await teach_photos("sim", simulate_hand=True)
    if record is None:
        return 1
    answers: queue.Queue = queue.Queue()
    asked = threading.Event()
    heard: list[str] = []

    def ask(question: str) -> str:  # nobody types: wait for the pointing answer
        print(f"[robot asks] {question}", flush=True)
        asked.set()
        heard.append(answers.get(timeout=60))
        return heard[-1]

    async def point() -> None:
        await asyncio.to_thread(asked.wait, 300)
        await asyncio.sleep(2)  # the robot parks and takes its still picture first
        state = call("/state")
        odd, tray = state["blocks"]["odd"]["xy"], state["tray"]["xy"]
        for tip in (odd, tray):
            call("/hand", {"tip": tip})
            await asyncio.sleep(2.5)  # held still: a point
        call("/hand", {"tip": None})

    pointer = asyncio.create_task(point())
    summary = await run_job(record, "sim", fake=True, ask_human=ask, page=False, answers=answers)
    await pointer
    blocks = call("/state")["blocks"]
    table = load_table()
    ok_x, ok_y = table["ok_zone"]["xy"]
    placed = {n: ("tray" if b["in_tray"] else "OK" if abs(b["xy"][0] - ok_x) < 0.06 and abs(b["xy"][1] - ok_y) < 0.03 else "?")
              for n, b in blocks.items() if b["xy"][0] < 1}
    print(f"\nAnswer: {heard[-1] if heard else '(none)'}\nWhere the parts ended: {placed}")
    ok = (bool(heard) and heard[-1].startswith("(answered by pointing)") and "reject tray" in heard[-1]
          and placed.get("odd") == "tray" and placed.get("reject2") == "tray" and summary["finished"])
    print("Teaching with photos and pointing work." if ok else "FAILED: see above.")

    # 3. Run it again as a skill: new parts, nobody answers. It must remember the pointed answer.
    save("point-check", record.name)
    deal_new_parts()

    def nobody(question: str) -> str:
        print(f"[robot asks again] {question}", flush=True)
        return ""

    again = await run_job(record_of("point-check"), "sim", fake=True, ask_human=nobody, page=False)
    blocks = call("/state")["blocks"]
    remembered = again.get("questions", 0) == 0 and blocks["odd"]["in_tray"] and again["finished"]
    print("Run again as a skill: it remembered the answer and didn't ask." if remembered
          else "FAILED: the second run asked again or misplaced the part.")
    return 0 if ok and remembered else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
