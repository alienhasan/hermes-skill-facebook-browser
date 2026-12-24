#!/usr/bin/env bash
# Create the dedicated Playwright venv for the Facebook Browser skill.
# Usage: bash scripts/setup.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SKILL_DIR="$(dirname "$SCRIPT_DIR")"
VENV="${FB_VENV:-${FB_DATA_DIR:-$HOME/.local/share/facebook-browser}/venv}"

echo "[fb] Creating venv at $VENV"
mkdir -p "$(dirname "$VENV")"
if [ ! -x "$VENV/bin/python" ]; then
  python3 -m venv "$VENV"
fi

echo "[fb] Installing dependencies"
"$VENV/bin/pip" install --upgrade pip >/dev/null
"$VENV/bin/pip" install -r "$SKILL_DIR/requirements.txt"

echo "[fb] Installing Chromium for Playwright (skips if already cached)"
"$VENV/bin/python" -m playwright install chromium

echo "[fb] Done. Try: $SKILL_DIR/scripts/fb status"
