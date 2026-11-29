"""Second opinion at the end of a job: Gemini looks at a fresh photo of the table.

Our code already counts where every part was placed (showme/report.py). This is a separate
check that never sees that count: Gemini answers a few guided questions about the final photo
(where each part is now, where it should be, what differs) and only then says done or not.
The shift report shows both, and flags it when they disagree, so a person knows to look.
The guided-questions shape follows the success detector in Google DeepMind's robotics SDK,
made strict instead of lenient: here "done" must mean every part is right.
"""

from __future__ import annotations

from showme import models

FINAL_CHECK_PROMPT = """Overhead photo of a robot work table, taken after a robot arm finished a job.
The job: {job}
Ignore the robot arm, the printed paper mat, its black square markers, lines and text.
Answer these in order before you judge:
1. Where is each part the job is about, right now?
2. Where should each of those parts be if the job was done right?
3. What is different, if anything (a part in the wrong place, a part left over, parts stacked)?
Then judge strictly: done only if every part the job covers is where it should be.
Answer only JSON:
{{"parts_now": "<1>", "should_be": "<2>", "differences": "<3, or 'none'>",
 "done": true or false, "why": "<one short sentence>"}}"""


async def final_check(job: str, jpeg: bytes) -> dict:
    """Gemini's own verdict on the final photo. Never raises: if the call fails, the verdict
    says so and the report shows it as not checked."""
    from showme.gemini import ask

    if not job:
        return {"done": None, "why": "not checked: no job description to check against"}
    try:
        verdict = await ask(FINAL_CHECK_PROMPT.format(job=job), [jpeg], models.DEEP)
    except Exception as error:  # noqa: BLE001 - a failed check must not lose the report
        return {"done": None, "why": f"not checked: {str(error)[:160]}"}
    done = verdict.get("done")
    verdict["done"] = done if isinstance(done, bool) else None
    return verdict


def agreement(verdict: dict, finished: bool) -> str:
    """'agree', 'disagree' or 'unchecked'."""
    if verdict.get("done") is None:
        return "unchecked"
    return "agree" if verdict["done"] == bool(finished) else "disagree"
