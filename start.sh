#!/bin/bash
# Start the RUA station and a MuJoCo simulator together, in the right order,
# and only report READY once the station is actually getting feedback from the arm.
#
#   ./start.sh          pump-panel simulator (sim.py)
#   ./start.sh show     "Show me once" simulator: three blocks and the tray (show_sim.py)
#   ./start.sh sorting  "Show me once" simulator: the parts-sorting demo job
#   ./start.sh real 1   the REAL arm (plugged in by USB) and USB camera 1 as the "table" camera;
#                       then add --camera table to the commands. Leave out the number for no camera.
#
#   SIM_GRIPPER=soft ./start.sh sorting   the simulator with Hebbian's soft gripper and wrist
#                       camera instead of the stock jaws (the station and the simulator both)
#
# Works on macOS and on Linux/WSL. Logs go to logs/station.log and logs/sim.log.
cd "$(dirname "$0")"
MODE="${1:-panel}"; shift 2>/dev/null
EXTRA="$*"   # anything after the mode goes to the simulator, e.g. --arm-misplaced 0.008,-0.006
case "$MODE" in
  panel) SIM=sim.py ;;
  show) SIM=show_sim.py ;;
  sorting) SIM="show_sim.py --scene sorting" ;;
  real) SIM="" ;;
  *) echo "usage: ./start.sh [panel|show|sorting|real [camera number]]"; exit 1 ;;
esac
. ./arms_registry.sh

./release_arm.sh "$MODE"
pkill -f "rua serve"; pkill -f hebbian-robot-use-media; pkill -f hebbian-rua-media; pkill -f "python sim.py"; pkill -f "python show_sim.py"; sleep 1
rm -rf /tmp/rua-station && mkdir -p /tmp/rua-station logs

# setsid keeps the processes alive after this script exits on Linux; macOS has no setsid.
background() { if command -v setsid >/dev/null; then setsid nohup "$@"; else nohup "$@"; fi; }
# RUA 0.1.8 on needs a LiveKit account for remote cameras, or this flag to use only the cameras
# plugged into this computer, which is all we use. Older RUA doesn't know the flag.
LOCAL=""
if [ -z "${LIVEKIT_URL:-}" ] && uv run rua serve --help 2>/dev/null | grep -q -- "--local-only-no-remote-cameras"; then
  LOCAL="--local-only-no-remote-cameras"
fi
if [ "$MODE" = real ]; then
  CAMERA=""; [ -n "$EXTRA" ] && CAMERA="--camera table=$EXTRA"
  background uv run rua serve --profile auto $LOCAL $CAMERA --work-directory /tmp/rua-station > logs/station.log 2>&1 &
else
  # RUA keeps renaming its simulator profile, so find it by what it is (rua_sim/profile.py).
  if [ "${SIM_GRIPPER:-stock}" = soft ]; then
    SIM_PROFILE="$(uv run python -m rua_sim.profile soft 2>/dev/null | tail -1)"; EXTRA="$EXTRA --gripper soft-gripper-camera"
  else
    SIM_PROFILE="$(uv run python -m rua_sim.profile 2>/dev/null | tail -1)"
  fi
  [ -n "$SIM_PROFILE" ] || { echo "Can't find RUA's simulator profile. Run ./setup.sh, then ./studies/rua_check.sh."; exit 1; }
  echo "Simulator profile: $SIM_PROFILE"
  # The simulator first: building it can take longer than RUA 0.1.8's station waits for it (30 s)
  # on a slower laptop. It then waits for the station's socket, and the station starts after it.
  background uv run python $SIM $EXTRA > logs/sim.log 2>&1 &
  for i in $(seq 1 180); do
    grep -q "waiting for the station" logs/sim.log 2>/dev/null && break
    grep -q "Traceback" logs/sim.log 2>/dev/null && { echo "The simulator failed to start:"; tail -15 logs/sim.log; exit 1; }
    [ $((i % 15)) -eq 0 ] && echo "Building the simulator... (${i} s)"
    sleep 1
  done
  WAIT=""
  uv run rua serve --help 2>/dev/null | grep -q -- "--simulator-connect-seconds" && WAIT="--simulator-connect-seconds 120"
  background uv run rua serve --profile "$SIM_PROFILE" $LOCAL $WAIT --work-directory /tmp/rua-station > logs/station.log 2>&1 &
fi

for i in $(seq 1 120); do
  sleep 1
  if curl -s 127.0.0.1:8792/state | grep -q '"mode":"disabled"'; then
    if [ "$MODE" = real ]; then
      echo "READY: station running with the real arm${CAMERA:+ and camera table}. The big screen opens at http://127.0.0.1:8811/stage once a job runs."
    else
      echo "READY: station + $SIM running. Live view: http://127.0.0.1:8800/live"
    fi
    exit 0
  fi
done
echo "NOT READY after 120 s. Last lines of the logs:"
tail -5 logs/station.log
[ "$MODE" = real ] || tail -15 logs/sim.log
if [ "$MODE" = real ] && grep -q "must start with torque off" logs/station.log; then
  echo "The arm's motors are still holding from the last session. HOLD THE ARM, switch its power off"
  echo "for 5 seconds and back on, lower it to rest, then run this again."
  exit 1
fi
[ "$MODE" = real ] && echo "Real arm: is it plugged in and powered? Is another program using it (Antigravity, LeRobot, a second station)? Only one can hold the arm's USB port: close the other. Ask Hebbian staff whether the arm is registered (rua serve --profile auto)."
exit 1
