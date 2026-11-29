"""Which Gemini 4 model does which job.

Two roles, because speed and depth pull different ways:

    FAST  every agent step, finding parts, checking a result, the vision test.
          The robot waits for each of these, so speed matters most.
          GEMINI_FAST_MODEL in .env, default gemini-4-hydrogen (Google's fast robotics model).
    DEEP  one-off reasoning the robot doesn't wait on mid-move: working out the job from a
          demonstration or a phone video.
          GEMINI_DEEP_MODEL in .env, default gemini-4-carbon (the hackathon's headline model).

GEMINI_MODEL, if set, is used for both (the older single setting). If the key can't use a
model (not released to it, or paid tier only), we fall back to gemini-4-argon and say so
once. AGENT_MODEL still overrides the agent completely (OpenRouter, a local server).
"""

import os

from hebbian_rua.client.environment import load_environment

FAST, DEEP = "fast", "deep"
DEFAULTS = {FAST: "gemini-4-hydrogen", DEEP: "gemini-4-carbon"}
FALLBACK = "gemini-4-argon"

_unavailable: set[str] = set()


def candidates(role: str) -> list[str]:
    """Models to try for this role, in order: the chosen one, then the fallback."""
    load_environment()
    chosen = os.environ.get(f"GEMINI_{role.upper()}_MODEL") or os.environ.get("GEMINI_MODEL") or DEFAULTS[role]
    return [m for m in dict.fromkeys([chosen, FALLBACK]) if m not in _unavailable] or [FALLBACK]


def model_for(role: str) -> str:
    return candidates(role)[0]


def is_model_unavailable(code: int, message: str) -> bool:
    """True when the API refused because of the MODEL (unknown to this key, not enabled, paid
    tier only), not because of the request or the key itself."""
    text = (message or "").lower()
    if code == 404:
        return True
    return code in (400, 403) and "model" in text and any(
        words in text for words in ("not found", "not supported", "not available", "permission",
                                    "access", "is not", "billing", "paid", "free tier"))


def mark_unavailable(model: str, why: str) -> None:
    if model not in _unavailable:
        _unavailable.add(model)
        print(f"[gemini] {model} isn't available to this key ({why[:120]}); using {FALLBACK} instead", flush=True)
