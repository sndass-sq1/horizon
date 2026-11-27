#!/usr/bin/env bash
# Copy EyeBreak to its Windows folder and optionally launch it.
# Usage: ./install.sh [TARGET_DIR] [--launch] [--fast]
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TARGET="/mnt/c/Users/SanthoshNarayanadass/EyeBreak"
LAUNCH=0
FAST=0
for arg in "$@"; do
  case "$arg" in
    --launch) LAUNCH=1 ;;
    --fast) FAST=1 ;;
    -*) echo "unknown option: $arg" >&2; exit 2 ;;
    *) TARGET="$arg" ;;
  esac
done

mkdir -p "$TARGET"
cp "$SRC/eyebreak.pyw" "$SRC/eyebreak_core.py" "$TARGET/"
echo "Copied eyebreak.pyw and eyebreak_core.py to $TARGET"

if [ "$LAUNCH" -eq 1 ]; then
  WIN_TARGET="$(wslpath -w "$TARGET")"
  ARGS="\"$WIN_TARGET\\eyebreak.pyw\""
  if [ "$FAST" -eq 1 ]; then
    mkdir -p "$TARGET/data"
    ARGS="$ARGS --fast --data-dir \"$WIN_TARGET\\data\""
  fi
  cd /mnt/c  # avoid running Windows commands from a UNC (\\wsl$) cwd
  # Start-Process detaches; `cmd.exe /c start` would keep this script waiting
  # until the app exits (the child inherits WSL interop handles).
  powershell.exe -NoProfile -Command "Start-Process -FilePath pyw.exe -ArgumentList '$ARGS'"
  echo "Launched EyeBreak from $WIN_TARGET"
fi
