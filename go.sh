#!/bin/bash
# One command for a whole session: starts everything, then a menu. No second terminal needed.
#
#   ./go.sh                  practise in the simulator
#   ./go.sh real             the real arm; finds the overhead USB camera by itself (the one that sees the mat)
#   ./go.sh real usb:2       the real arm, with USB camera 2 (skip the search)
#   ./go.sh real table 1     the real arm, with camera 1 read through the RUA station
#
# Run ./setup.sh once first (installs the packages and saves your Gemini key).
cd "$(dirname "$0")" || exit 1
export PATH="$HOME/.local/bin:$PATH"
MODE="${1:-sim}"
RUN="uv run python show_me_once.py"
. ./arms_registry.sh

command -v uv >/dev/null && [ -d .venv ] || { echo "Not set up yet. Run ./setup.sh first."; exit 1; }
have_key() { grep -Eq '^GEMINI_API_KEY=[^[:space:]]+' .env 2>/dev/null && ! grep -q '^GEMINI_API_KEY=paste-your-key-here' .env; }

open_url() {  # open a page in the browser, a moment after the command that serves it has started
  ( sleep "${2:-4}"
    if command -v open >/dev/null; then open "$1"
    elif command -v wslview >/dev/null; then wslview "$1"
    elif command -v explorer.exe >/dev/null; then explorer.exe "$1"
    elif command -v xdg-open >/dev/null; then xdg-open "$1"
    fi ) >/dev/null 2>&1 &
}
step() {  # run one step; Ctrl+C stops the step and comes back to the menu
  echo; echo "---- $1 ----"; shift
  "$@"; local code=$?
  [ $code -eq 0 ] || echo "(that step ended with a problem or was stopped; the menu is still here)"
  return $code
}
done_today() { [ "$(cat "records/.done_$1" 2>/dev/null)" = "$(date +%F)" ] && printf 'done today' || printf 'not yet today'; }
mark_done() { mkdir -p records; date +%F > "records/.done_$1"; }

# Put back exactly the tested packages, in case another tool (for example Antigravity's
# robotics setup, which installs LeRobot) changed this folder's .venv. Quick when nothing changed.
uv sync --locked -q 2>/dev/null || echo "Note: couldn't check the packages (offline?); carrying on with what's installed."

# ---- start ---------------------------------------------------------------------------
# ACTION (set by ./show.sh and ./run.sh) does one thing and exits instead of the menu, and
# reuses a station that is already running, so the simulator keeps its table between them.
station_up() { curl -sf -m 2 http://127.0.0.1:8792/state >/dev/null 2>&1; }
sim_up() { curl -sf -m 2 http://127.0.0.1:8800/state >/dev/null 2>&1; }
FAKE_GEMINI=""; FAKE_BRAIN=""
if [ "$MODE" = sim ]; then
  CAM=sim
  if ! have_key; then
    FAKE_GEMINI="--fake-gemini"; FAKE_BRAIN="--fake-brain"
    echo "No Gemini key saved: the simulator runs with a stand-in for Gemini (./setup.sh key adds one)."
  fi
  if [ -n "${ACTION:-}" ] && station_up && sim_up; then
    echo "The simulator is already running: using it."
  else
    ./start.sh sorting || exit 1
    open_url http://127.0.0.1:8800/live 1
  fi
elif [ "$MODE" = real ]; then
  have_key || { echo "The real arm needs a Gemini key. Run ./setup.sh key first."; exit 1; }
  REUSE=""; [ -n "${ACTION:-}" ] && station_up && REUSE=1
  if [ -z "$REUSE" ]; then
    echo "Checking the arm is registered on this computer..."
    $RUN arm-check || { echo "Fix that and run ./go.sh real again."; exit 1; }
  fi
  if [ "$2" = table ]; then
    CAM=table; [ -n "$REUSE" ] || ./start.sh real "${3:-1}" || exit 1
  else
    CAM="$2"
    if [ -z "$CAM" ]; then
      echo "Looking for the overhead camera (the one that sees the mat)..."
      FOUND="$($RUN find-camera 2>/dev/null)"; echo "$FOUND" | grep -v '^usb:'
      CAM="$(echo "$FOUND" | grep '^usb:[0-9]*$' | tail -1)"
      [ -n "$CAM" ] || { echo "Fix that and run ./go.sh real again, or name the camera: ./go.sh real usb:1"; exit 1; }
    fi
    echo "Overhead camera: $CAM"
    [ -n "$REUSE" ] || ./start.sh real || exit 1
  fi
  [ -n "$REUSE" ] || $RUN doctor --camera "$CAM"
else
  echo "usage: ./go.sh [sim | real [usb:N | table N]]"; exit 1
fi
# the real overhead camera, for ./show.sh and ./run.sh when the station was already running
[ -n "${ACTION:-}" ] && [ "$MODE" = real ] && [ -n "$REUSE" ] && [ -z "$CAM" ] && {
  CAM="$($RUN find-camera 2>/dev/null | grep '^usb:[0-9]*$' | tail -1)"
  [ -n "$CAM" ] || { echo "Can't find the overhead camera: name it, e.g. ./run.sh $SKILL real usb:1"; exit 1; }
}

trap : INT   # Ctrl+C stops the running step, not this menu
SKILL_ARG=()

teach_hand() {
  echo "A browser page opens. Allow the camera, press Start show, show the job with one hand"
  echo "(pinch to grab, pinch again to let go; say the rule out loud if you like), press Stop show,"
  echo "then come back here and press Ctrl+C."
  open_url http://127.0.0.1:8810/hand
  step "Teach by hand" $RUN mirror --camera "$CAM"
}
teach_photos() {
  if [ "$MODE" = sim ]; then
    echo "In the simulator a simulated hand sorts two parts for you; watch it at http://127.0.0.1:8800/live"
    step "Teach with photos" $RUN teach-photos --camera sim --simulate-hand
  else
    echo "Put the parts in NEW PARTS. Keep your hands off the mat until it says it's watching, then sort"
    echo "a few parts into OK and the tray with your own hands, and take your hands away: the AFTER"
    echo "photo is taken once the mat is still for 2 seconds. Then you can type the rule in a few words."
    echo "(If the hall light flickers and it never settles: Ctrl+C, then"
    echo " uv run python show_me_once.py teach-photos --camera $CAM --manual)"
    step "Teach with photos" $RUN teach-photos --camera "$CAM"
  fi
}
teach_video() {
  have_key || { echo "Teaching by video needs a Gemini key (./setup.sh key)."; return; }
  echo "Film the job from above in one take, under a minute, saying the rule out loud helps."
  read -r -p "Drag the video file into this window and press Enter: " VIDEO
  VIDEO="${VIDEO%\"}"; VIDEO="${VIDEO#\"}"; VIDEO="${VIDEO%\'}"; VIDEO="${VIDEO#\'}"; VIDEO="${VIDEO//\\ / }"; VIDEO="${VIDEO% }"
  [ -f "$VIDEO" ] || { echo "No file at: $VIDEO"; return; }
  step "Teach by video" $RUN understand --video "$VIDEO"
}
name_skill() {  # after a teaching: keep it as a named skill
  [ $? -eq 0 ] || return
  read -r -p "Save this as a skill? Type a name (e.g. sort-rejects), or Enter to skip: " NAME
  [ -n "$NAME" ] && $RUN skill-save --skill "$NAME"
}
choose_skill() {  # before a job: which skill (Enter = the latest teaching)
  SKILL_ARG=()
  [ -n "$($RUN skills 2>/dev/null | grep '^  ')" ] || return 0
  $RUN skills | grep '^  '
  read -r -p "Which skill? Type its name, or Enter for the latest teaching: " NAME
  [ -n "$NAME" ] && SKILL_ARG=(--skill "$NAME")
  return 0
}
do_job() {
  [ -f records/latest.txt ] || { echo "Teach the job first."; return; }
  echo "The big-screen view opens in the browser. Answer the robot's questions there, or by pointing"
  echo "on the mat: at the part, hold still a second, then at where it goes."
  echo "When the job is done, open the shift report from that page, then press Ctrl+C here."
  open_url http://127.0.0.1:8811/stage
  step "Do the job" $RUN agent --camera "$CAM" $FAKE_BRAIN "${SKILL_ARG[@]}" "$@"
}
restart() { if [ "$MODE" = sim ]; then ./start.sh sorting; elif [ "$CAM" = table ]; then ./start.sh real "${3:-1}"; else ./start.sh real; fi; }

if [ -n "${ACTION:-}" ]; then  # ./show.sh or ./run.sh: one thing, then exit
  case "$ACTION" in
    show) teach_photos && $RUN skill-save --skill "$SKILL"; exit $? ;;
    run)
      if [ "$MODE" = sim ]; then $RUN sim-deal; fi   # the simulator: new parts for this run
      SKILL_ARG=(--skill "$SKILL"); do_job; exit $? ;;
  esac
fi

while true; do
  echo
  echo "================ Show me once ($MODE, camera $CAM) ================"
  if [ "$MODE" = real ]; then
    echo " First, once per table setup, in this order:"
    echo "   1  Check the camera sees the mat        ($(done_today calibrate))"
    echo "   2  Measure where the arm stands         ($(done_today arm))"
    echo "   3  Grip check with one part             ($(done_today grip))"
  else
    echo "   1  Teach: a demonstration recorded for you, then the judge changes the table"
  fi
  echo " Teach the job:"
  echo "   t  Teach with photos: sort a few parts with your own hands (recommended)"
  echo "   h  Teach by hand (the arm mirrors your hand)"
  echo "   v  Teach by phone video"
  echo " Then:"
  echo "   j  Do the job (pick a saved skill, or the latest teaching)"
  echo "   p  Do the job, waiting for my OK on each plan"
  echo " Other:"
  echo "   d  Health check      r  Restart the station      q  Quit"
  read -r -p "Choose: " CHOICE || break
  case "$CHOICE" in
    1) if [ "$MODE" = real ]; then
         step "Camera and mat" $RUN calibrate --camera "$CAM" && mark_done calibrate && open_url "file://$PWD/records/calibration.jpg" 0
       else
         step "Recorded demonstration" $RUN sim-demo --odd --said "red marks are rejects"
       fi ;;
    2) [ "$MODE" = real ] && step "Where the arm stands" $RUN calibrate-arm --camera "$CAM" && mark_done arm ;;
    3) [ "$MODE" = real ] && step "Grip check" $RUN grip-check --camera "$CAM" && mark_done grip ;;
    t) teach_photos; name_skill ;;
    h) teach_hand; name_skill ;;
    v) teach_video; name_skill ;;
    j) choose_skill; do_job ;;
    p) choose_skill; do_job --approve-plans ;;
    d) step "Health check" $RUN doctor --camera "$CAM" ;;
    r) restart "$@" ;;
    q) break ;;
    *) echo "Type one of the letters or numbers shown." ;;
  esac
done

read -r -p "Stop the station too? [Y/n] " STOP
case "$STOP" in n|N) echo "Left running." ;; *) ./release_arm.sh "$MODE"; pkill -f "rua serve"; pkill -f hebbian-robot-use-media; pkill -f hebbian-rua-media; pkill -f "python show_sim.py"; echo "Stopped." ;; esac
