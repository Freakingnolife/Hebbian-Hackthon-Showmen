#!/bin/bash
# Do a saved skill. Show once, run as often as you like.
#
#   ./run.sh                               list the saved skills
#   ./run.sh sort-rejects                  in the simulator (new parts are put out for each run)
#   ./run.sh sort-rejects real             on the real arm
#   ./run.sh sort-rejects real usb:1       ... naming the overhead camera
#
# If it meets a part it wasn't shown, it asks: type the answer or point on the mat. The answer is
# kept with the skill, so next time it already knows.
cd "$(dirname "$0")" || exit 1
if [ -z "$1" ]; then exec uv run python show_me_once.py skills; fi
SKILL="$1"; shift
uv run python show_me_once.py skills | grep -q "^  $SKILL " || {
  uv run python show_me_once.py skills; echo; echo "No skill called '$SKILL'. Teach it first: ./show.sh $SKILL"; exit 1; }
ACTION=run SKILL="$SKILL" exec ./go.sh "${@:-sim}"
