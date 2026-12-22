#!/usr/bin/env bash
# DEBUG ONLY: drive the TV's lights over ADB via TV Light Sync's DebugReceiver.
# Usage: tv-light.sh on|off|init|rgb R G B|raw HEX|connect|disconnect [--light 41|01|both] [--rsp]
# Env: TV_HOST (192.168.50.21), ADB_CLIENT_DIR (~/Developer/Github/adb-debugging), PY (python with adb-shell).
# Opens the app on the TV in direct mode (SyncService stopped) and leaves the light connected.
set -euo pipefail
HOST="${TV_HOST:-192.168.50.21}"
CLIENT_DIR="${ADB_CLIENT_DIR:-$HOME/Developer/Github/adb-debugging}"
PY="${PY:-python3}"
usage() { sed -n 3p "$0" >&2; exit 2; }

light=41 mode="" args=()
while (($#)); do
  case "$1" in
    --light) light="${2:?}"; shift 2 ;;
    --rsp) mode=" --es mode rsp"; shift ;;
    *) args+=("$1"); shift ;;
  esac
done
[[ "$light" =~ ^(41|01|both)$ ]] || usage
((${#args[@]})) || usage

frames=()
case "${args[0]}" in
  on) frames=(7E0004F00001FF00EF) ;;
  off) frames=(7E0004000000FF00EF) ;;
  init) frames=(7E0783 7E0404 7E0004F00001FF00EF) ;;  # MELK-OA10 login handshake, then power on
  rgb)
    ((${#args[@]} == 4)) || usage
    for v in "${args[@]:1}"; do [[ "$v" =~ ^[0-9]{1,3}$ ]] && ((10#$v <= 255)) || usage; done
    frames=("$(printf '7E000503%02X%02X%02X00EF' "$((10#${args[1]}))" "$((10#${args[2]}))" "$((10#${args[3]}))")") ;;
  raw)
    [[ "${args[1]:-}" =~ ^([0-9A-Fa-f]{2})+$ ]] || usage
    frames=("${args[1]}") ;;
  connect|disconnect) ;;
  *) usage ;;
esac

bc="am broadcast -n com.pralabs.tvsync/.DebugReceiver --es light $light"
{
  if [[ "${args[0]}" == disconnect ]]; then
    echo "$bc --es cmd disconnect"
  else
    echo "am start -n com.pralabs.tvsync/.MainActivity --ez direct true"
    echo "sleep 1"
    echo "$bc --es cmd connect"
    echo "sleep 4"
    for f in ${frames[@]+"${frames[@]}"}; do
      echo "$bc --es hex $f$mode"
      echo "sleep 1"
    done
  fi
} | "$PY" "$CLIENT_DIR/tools/device.py" --host "$HOST" --timeout 60 --batch
