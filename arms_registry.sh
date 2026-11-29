# Sourced by go.sh and start.sh. The organisers keep every hackathon arm's setup and
# calibration in one shared registry (Hebbian-Robotics/so101-arm-configs). With the real
# arm we keep a copy beside this folder, bring it up to date, and point RUA at it, so
# `rua serve --profile auto` and `rua so101-discover` find the arm without copying files.
# Set SO101_SETUP_DIRECTORY yourself to use another folder (for example ~/.config/so101-setup).
if [ -z "${SO101_SETUP_DIRECTORY:-}" ] && [ "${MODE:-}" = real ]; then
  arms_dir="../so101-arm-configs"
  if [ -d "$arms_dir/.git" ]; then
    git -C "$arms_dir" pull -q --ff-only 2>/dev/null || true   # staff may add arms during the day
  else
    echo "Getting the organisers' arm registry (so101-arm-configs)..."
    git clone -q --depth 1 https://github.com/Hebbian-Robotics/so101-arm-configs.git "$arms_dir" 2>/dev/null \
      || echo "Couldn't download the arm registry (offline?): using this computer's own arm setup."
  fi
  if [ -d "$arms_dir/arms" ]; then
    SO101_SETUP_DIRECTORY="$(cd "$arms_dir" && pwd)"; export SO101_SETUP_DIRECTORY
    echo "Arm registry: $SO101_SETUP_DIRECTORY"
  fi
fi
