#!/bin/bash
# Let the arm go limp before the station stops. RUA keeps the motors holding (torque on) if
# its station is just killed, and the next start then refuses with "All SO-101 motors must
# start with torque off". Asks the person to hold the arm first: it drops when released.
# Used by go.sh (quit) and start.sh (restart). Does nothing when no station or arm is holding.
cd "$(dirname "$0")" || exit 0
[ "${1:-}" = real ] || exit 0                              # the simulator arm needs no care
state="$(curl -sf -m 2 http://127.0.0.1:8792/state 2>/dev/null)" || exit 0
echo "$state" | grep -q '"mode":"disabled"' && exit 0      # already limp
echo "$state" | grep -q '"mode"' || exit 0                  # no arm reported
if [ -t 0 ]; then
  echo "The arm is holding its pose. HOLD THE ARM with one hand: it goes limp when the station stops."
  read -r -t 15 -p "Press Enter when you're holding it (or wait 15 s)... " _ || echo
fi
uv run hebbian-rua disable arm >/dev/null 2>&1 && echo "Arm released (torque off)." \
  || echo "Couldn't release the arm through the station; if the next start says 'torque off', hold the arm and switch its power off and on."
