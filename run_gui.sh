#!/usr/bin/env bash
# SUDO SPANDR - Forensic Ghidra Desktop Workstation (GUI) Launcher
set -e

# Resolve directory of this script
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# Check if PyQt6 is installed
if ! python3 -c "import PyQt6" >/dev/null 2>&1; then
    echo "[!] PyQt6 is required for the GUI workstation. Install via: pip install -r requirements.txt (or sudo apt install python3-pyqt6)"
    exit 1
fi

# Ensure X11 display is available
if [ -z "$DISPLAY" ]; then
    export DISPLAY=":0.0"
fi

# Launch Ghidra-Style Forensic GUI
echo "[*] Launching SUDO SPANDR Ghidra Forensic Workstation..."
python3 "$SCRIPT_DIR/gui_app.py" "$@"
