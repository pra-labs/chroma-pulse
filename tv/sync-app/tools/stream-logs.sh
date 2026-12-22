#!/usr/bin/env bash
# Streams the TV sync app's logcat (tag TvSync) into a file on this Mac.
# Usage: stream-logs.sh <output-file> [tv-host]
# Needs the adb-debugging client: set ADB_CLIENT_DIR (default ~/Developer/Github/adb-debugging)
# and PY (python with adb-shell installed). Follow with: tail -f <output-file>
set -uo pipefail
OUT="${1:?usage: stream-logs.sh <output-file> [tv-host]}"
HOST="${2:-192.168.1.154}"
CLIENT_DIR="${ADB_CLIENT_DIR:-$HOME/Developer/Github/adb-debugging}"
PY="${PY:-python3}"
touch "$OUT"
while true; do
  # Dump the TvSync buffer, then clear it so each line is written once.
  batch=$(printf 'logcat -d -s TvSync:V\nlogcat -c\n' \
    | timeout 40 "$PY" "$CLIENT_DIR/tools/device.py" --host "$HOST" --timeout 20 --batch 2>/dev/null)
  printf '%s\n' "$batch" | grep -E '^[0-9]{2}-[0-9]{2} ' >> "$OUT"
  sleep 2
done
