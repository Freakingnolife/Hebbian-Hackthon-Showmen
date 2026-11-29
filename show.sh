#!/bin/bash
# Teach the robot a job and save it as a named skill.
#
#   ./show.sh sort-rejects                 in the simulator (a simulated hand shows the job)
#   ./show.sh sort-rejects real            on the real arm: sort a few parts with your own hands
#   ./show.sh sort-rejects real usb:1      ... naming the overhead camera
#
# The overhead camera takes a photo BEFORE, you sort a few parts by hand, it takes AFTER once the
# mat is still. Then run it with ./run.sh sort-rejects, as often as you like.
cd "$(dirname "$0")" || exit 1
[ -n "$1" ] || { echo "usage: ./show.sh <skill name> [real [usb:N]]     e.g. ./show.sh sort-rejects real"; exit 1; }
SKILL="$1"; shift
ACTION=show SKILL="$SKILL" exec ./go.sh "${@:-sim}"
