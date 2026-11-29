#!/bin/bash
# One-time setup. Safe to run again.
#
#   ./setup.sh        install what's missing, ask for your Gemini key, then check everything
#   ./setup.sh key    replace the Gemini key
#
# The key is typed hidden, saved only in .env on this computer, and never uploaded
# (.env is in .gitignore). Get a key at https://aistudio.google.com
cd "$(dirname "$0")" || exit 1

have_key() { grep -Eq '^GEMINI_API_KEY=[^[:space:]]+' .env 2>/dev/null && ! grep -q '^GEMINI_API_KEY=paste-your-key-here' .env; }

ask_key() {
  if [ ! -t 0 ]; then
    echo "No Gemini key saved, and nobody to ask (not a terminal). Run ./setup.sh in a terminal."; return 1
  fi
  echo "Paste your Gemini API key and press Enter (nothing shows while you type or paste)."
  echo "No key yet? Press Enter to skip: the simulator still works with a stand-in."
  read -r -s -p "Gemini key: " KEY; echo
  KEY="$(printf '%s' "$KEY" | tr -d '[:space:]')"
  [ -z "$KEY" ] && { echo "Skipped. Run ./setup.sh key when you have one."; return 1; }
  [ -f .env ] || cp .env.example .env
  # replace the key line and keep everything else in .env (model choices and so on)
  grep -v '^GEMINI_API_KEY=' .env > .env.new
  { printf 'GEMINI_API_KEY=%s\n' "$KEY"; cat .env.new; } > .env && rm -f .env.new
  chmod 600 .env
  unset KEY
  echo "Key saved in .env (this computer only)."
}

if [ "$1" = key ]; then ask_key; exit $?; fi

echo "1 of 3  Tools"
export PATH="$HOME/.local/bin:$PATH"
if ! command -v uv >/dev/null; then
  echo "  Installing uv (Python project manager)..."
  curl -LsSf https://astral.sh/uv/install.sh | sh || { echo "  Could not install uv. Check the internet connection and run ./setup.sh again."; exit 1; }
  export PATH="$HOME/.local/bin:$PATH"
fi
echo "  Installing the project's packages (the first time takes a few minutes)..."
uv sync || { echo "  uv sync failed. Check the internet connection and run ./setup.sh again."; exit 1; }

echo "2 of 3  Gemini key"
if have_key; then echo "  A key is already saved (./setup.sh key replaces it)."; else ask_key; fi

echo "3 of 3  Check"
uv run python show_me_once.py doctor
echo
echo "Next: ./go.sh        practise in the simulator"
echo "      ./go.sh real   the real arm and the overhead camera"
