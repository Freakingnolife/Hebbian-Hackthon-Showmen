"""The shift report: one page a manager can read after the robot did a job.

Saved as report.html in the run's folder (photos built in, so the one file can be emailed or
opened anywhere) and linked from the agent page when the job ends. It says what the job was,
what the robot did (parts to the OK area, parts elsewhere such as the reject tray, misses,
questions it asked and the answers), how long it took, and shows the table before and after
and every plan it showed. It also shows two independent checks of the result side by side:
our own count, and Gemini's look at the final photo (showme/final_check.py).
"""

from __future__ import annotations

import base64
import html
import io
import re
from datetime import datetime
from pathlib import Path

from PIL import Image

PLACE = re.compile(r"^place_at\((-?[\d.]+), (-?[\d.]+)\)$")


def _img(path: Path, width: int = 520) -> str:
    img = Image.open(path).convert("RGB")
    if img.width > width:
        img = img.resize((width, round(img.height * width / img.width)))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=82)
    return f'<img src="data:image/jpeg;base64,{base64.b64encode(buf.getvalue()).decode()}">'


def _photos(folder: Path, prefix: str) -> list[Path]:
    return sorted(folder.glob(f"{prefix}_*.jpg"), key=lambda p: int(p.stem.split("_")[1]))


def in_ok_area(x: float, y: float, table: dict) -> bool:
    from showme.table import in_zone
    return in_zone(x, y, table["ok_zone"])


def count_places(log: list[str], table: dict) -> tuple[int, int]:
    """(parts placed in the OK area, parts placed elsewhere), from the agent's log."""
    to_ok = to_other = 0
    for line in log:
        if m := PLACE.match(line):
            if in_ok_area(float(m.group(1)), float(m.group(2)), table):
                to_ok += 1
            else:
                to_other += 1
    return to_ok, to_other


CHECK_BANNER = {
    "agree": ("ok", "Both checks agree."),
    "disagree": ("no", "The two checks disagree: a person should look at the table."),
    "unchecked": ("no", "Only our own count is available."),
}


def _checks(summary: dict, to_ok: int, to_other: int) -> str:
    verdict = summary.get("gemini_check")
    if not verdict:
        return ""
    css, banner = CHECK_BANNER[summary.get("checks", "unchecked")]
    done = verdict.get("done")
    said = "done" if done else "not done" if done is False else "not checked"
    ours = "finished" if summary.get("finished") else "not finished"
    detail = "".join(f"<li><b>{label}:</b> {html.escape(str(verdict[key]))}</li>"
                     for key, label in (("parts_now", "Parts now"), ("should_be", "Should be"),
                                        ("differences", "Differences")) if verdict.get(key))
    return f"""<h2>Two independent checks</h2>
<div class="tiles" style="grid-template-columns:1fr 1fr">
<div class="tile"><b>{ours}</b>Our count: {to_ok} to the OK area, {to_other} elsewhere</div>
<div class="tile"><b>{said}</b>Gemini's own look at the final photo: {html.escape(str(verdict.get('why', '')))}</div>
</div><p class="{css}"><b>{banner}</b></p>{f'<ul>{detail}</ul>' if detail else ''}"""


def build_report(folder: Path, log: list[str], summary: dict, table: dict, job: str = "") -> Path:
    to_ok, to_other = count_places(log, table)
    questions = []
    for i, line in enumerate(log):
        if line.startswith("ask_human: "):
            answer = log[i + 1].removeprefix("  answer: ") if i + 1 < len(log) else ""
            questions.append((line.removeprefix("ask_human: "), answer))
    photos, plans, final = _photos(folder, "photo"), _photos(folder, "plan"), folder / "final.jpg"
    minutes, seconds = divmod(int(summary.get("seconds", 0)), 60)
    outcome = "Job done" if summary.get("finished") else "Job not finished"
    tiles = [("Parts to the OK area", to_ok), ("Parts elsewhere (e.g. reject tray)", to_other),
             ("Missed grabs, retried", summary.get("misses", 0)), ("Questions to a person", len(questions)),
             ("Plans shown before moving", summary.get("plans", 0)), ("Time", f"{minutes} min {seconds:02d} s")]
    qa = "".join(f"<li><b>Robot:</b> {html.escape(q)}<br><b>Person:</b> {html.escape(a)}</li>" for q, a in questions)
    page = f"""<!doctype html><html><head><meta charset="utf-8"><title>Shift report: Show me once (SMO)</title>
<style>
body{{font:15px -apple-system,system-ui,sans-serif;max-width:1100px;margin:24px auto;padding:0 16px;color:#222}}
h1{{font-size:26px;margin:0}} .sub{{color:#666;margin:4px 0 18px}}
.tiles{{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin:14px 0}}
.tile{{background:#f4f4f2;border-radius:10px;padding:12px}} .tile b{{font-size:26px;display:block}}
.ok{{color:#1e7d32}} .no{{color:#b26a00}} .pics{{display:flex;gap:12px;flex-wrap:wrap}}
.pics img{{border-radius:8px;max-width:100%}} figure{{margin:0}} figcaption{{color:#666;font-size:13px}}
li{{margin-bottom:8px}}
</style></head><body>
<h1>Shift report <span class="{'ok' if summary.get('finished') else 'no'}">· {outcome}</span></h1>
<div class="sub">{datetime.now().strftime('%d %b %Y, %H:%M')} · Show me once (SMO) · model {html.escape(str(summary.get('model', '')))}</div>
{f'<p><b>The job, as taught:</b> {html.escape(job)}</p>' if job else ''}
<p><b>Robot's summary:</b> {html.escape(str(summary.get('summary') or ''))}</p>
<div class="tiles">{''.join(f'<div class="tile"><b>{v}</b>{k}</div>' for k, v in tiles)}</div>
{_checks(summary, to_ok, to_other)}
<h2>Before and after</h2>
<div class="pics">
{f'<figure>{_img(photos[0])}<figcaption>Before: the first photo</figcaption></figure>' if photos else ''}
{f'<figure>{_img(final)}<figcaption>After: the table when the job ended</figcaption></figure>' if final.exists() else f'<figure>{_img(photos[-1])}<figcaption>After: the last photo</figcaption></figure>' if len(photos) > 1 else ''}
</div>
{f'<h2>Questions it asked</h2><ul>{qa}</ul>' if questions else ''}
{('<h2>Plans it showed before moving</h2><div class="pics">' + ''.join(f'<figure>{_img(p, 360)}<figcaption>Plan {i}</figcaption></figure>' for i, p in enumerate(plans, 1)) + '</div>') if plans else ''}
<h2>Every step (the robot's log)</h2><ol>{''.join(f'<li>{html.escape(line)}</li>' for line in log if not line.startswith('  '))}</ol>
</body></html>"""
    out = folder / "report.html"
    out.write_text(page)
    return out
