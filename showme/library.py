"""Named skills: every job you show becomes a skill you can run again by name.

    ./show.sh sort-rejects        teach (with photos) and save it as the skill sort-rejects
    ./run.sh sort-rejects         do that skill, as often as you like
    ./run.sh                      list the saved skills

A skill is a teaching record in records/ (the photos or demonstration it was taught from),
named in records/skills/<name>.json. While the robot does a skill, every question it asks and
the person's answer, typed or pointed, is kept in that record (answers.json, with a close-up of
a pointed-at part), and given to the robot every later time it does the skill: it doesn't ask
again about a kind of part it has already been shown.
"""

import json
import re
from datetime import datetime
from pathlib import Path

RECORDS = Path(__file__).resolve().parents[1] / "records"
SKILLS = RECORDS / "skills"
NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")


def clean_name(name: str) -> str:
    name = name.strip().lower().replace(" ", "-")
    if not NAME.match(name):
        raise SystemExit(f"'{name}' isn't a usable skill name: use letters, numbers and dashes, like sort-rejects.")
    return name


def save(name: str, record_name: str | None = None) -> Path:
    """Name a teaching record as a skill (default: the latest teaching). Returns the record."""
    name = clean_name(name)
    record_name = record_name or (RECORDS / "latest.txt").read_text().strip()
    record = RECORDS / record_name
    if not record.is_dir():
        raise SystemExit(f"No teaching record {record_name} in records/.")
    SKILLS.mkdir(parents=True, exist_ok=True)
    (SKILLS / f"{name}.json").write_text(json.dumps(
        {"record": record_name, "taught": datetime.now().isoformat(timespec="minutes")}, indent=2))
    (RECORDS / "latest.txt").write_text(record_name)
    print(f"Saved as the skill '{name}'. Run it with: ./run.sh {name}")
    return record


def record_of(name: str) -> Path:
    path = SKILLS / f"{clean_name(name)}.json"
    if not path.exists():
        known = ", ".join(all_skills()) or "none yet"
        raise SystemExit(f"No skill called '{name}'. Saved skills: {known}. Teach one with ./show.sh <name>.")
    record = RECORDS / json.loads(path.read_text())["record"]
    if not record.is_dir():
        raise SystemExit(f"The skill '{name}' points at records/{record.name}, which is gone.")
    return record


def all_skills() -> list[str]:
    return sorted(p.stem for p in SKILLS.glob("*.json")) if SKILLS.is_dir() else []


def answers(record: Path) -> list[dict]:
    path = record / "answers.json"
    return json.loads(path.read_text()) if path.exists() else []


def remember(record: Path, question: str, answer: str, image: bytes | None = None) -> None:
    """Keep a question the robot asked and the person's answer with the skill's record."""
    kept = answers(record)
    entry = {"question": question, "answer": answer, "when": datetime.now().isoformat(timespec="minutes")}
    if image:
        entry["image"] = f"answer_{len(kept) + 1}.jpg"
        (record / entry["image"]).write_bytes(image)
    kept.append(entry)
    (record / "answers.json").write_text(json.dumps(kept, indent=2))


def list_skills() -> None:
    names = all_skills()
    if not names:
        print("No skills saved yet. Teach one: ./show.sh <name>   (for example ./show.sh sort-rejects)")
        return
    print("Saved skills:")
    for name in names:
        info = json.loads((SKILLS / f"{name}.json").read_text())
        record = RECORDS / info["record"]
        kept = len(answers(record)) if record.is_dir() else 0
        print(f"  {name:20s} taught {info['taught'].replace('T', ' ')}"
              + (f", {kept} answer(s) remembered" if kept else ""))
    print("Run one: ./run.sh <name>")
