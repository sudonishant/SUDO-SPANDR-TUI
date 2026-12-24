#!/usr/bin/env bash
# SUDO SPANDR Forensic TUI Launcher
set -e

# Resolve directory of this script
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# Check if rich is installed, if not, guide or install
if ! python3 -c "import rich" >/dev/null 2>&1; then
    echo "[*] Installing required 'rich' library..."
    python3 -m pip install --user -r requirements.txt 2>/dev/null || {
        echo "[!] pip install failed; attempting apt install for python3-rich..."
        sudo apt update && sudo apt install -y python3-rich
    }
fi

# Launch TUI
python3 "$SCRIPT_DIR/app.py" "$@"
