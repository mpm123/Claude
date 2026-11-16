#!/usr/bin/env bash
# macOS / Linux: keeps the clipper running, restarts it after a crash.
# macOS auto-start: add this script to System Settings > General > Login Items,
# and run:  sudo pmset -c sleep 0 disablesleep 1
cd "$(dirname "$0")/.."
while true; do
  python3 -m clipper run
  echo "clipper exited ($?), restarting in 30 s"; sleep 30
done
