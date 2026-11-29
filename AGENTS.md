# For AI coding agents working in this repository

This is a finished, tested robot project. Read `.agents/skills/show-me-once/SKILL.md`
before running anything: it has the commands and the rules.

The rules in short: never calibrate the arm's motors, never create or change the Python
environment (only `uv sync --locked`), never move the arm except through `show_me_once.py`
and `start.sh`, never print `.env`, one program on the arm at a time.
