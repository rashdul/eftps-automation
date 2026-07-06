#!/bin/bash
# Run ONCE as root to permanently fix all permission issues:
#   sudo bash /home/claude/projects/eftps-automation/scripts/setup_root.sh

set -e

EFTPS_BIN="/root/start_eftps.sh"
SUDOERS_FILE="/etc/sudoers.d/eftps-claude"
AUTOSTART_DIR="/root/.config/openbox"
DISPLAY_ENV=":99"

echo "=== EFTPS One-Time Root Setup ==="

# 1. Grant claude passwordless sudo: EFTPS launcher + process cleanup
cat > "$SUDOERS_FILE" << SUDOERS
claude ALL=(root) NOPASSWD: $EFTPS_BIN
claude ALL=(root) NOPASSWD: /usr/bin/pkill -f vnc_click.py
claude ALL=(root) NOPASSWD: /usr/bin/pkill -f eftps_automation.py
SUDOERS
chmod 440 "$SUDOERS_FILE"
visudo -c -f "$SUDOERS_FILE" && echo "[1/3] sudoers rule written → $SUDOERS_FILE" || echo "[1/3] ERROR: sudoers syntax failed, check $SUDOERS_FILE"

# 2. Add EFTPS to Openbox autostart (so it restarts with Openbox)
mkdir -p "$AUTOSTART_DIR"
cat > "$AUTOSTART_DIR/autostart" << 'AUTOSTART'
# EFTPS Batch Provider — always-on
DISPLAY=:99 "/root/EFTPS Batch Provider Client/EFTPS Batch Provider Client" &
AUTOSTART
echo "[2/3] Openbox autostart configured"

# 3. Launch EFTPS right now on display :99
DISPLAY="$DISPLAY_ENV" "$EFTPS_BIN" &
echo "[3/3] EFTPS launched on DISPLAY=$DISPLAY_ENV (PID $!)"

echo ""
echo "Done. From now on:"
echo "  - EFTPS launches automatically when Openbox starts"
echo "  - claude can launch it via: sudo \"$EFTPS_BIN\""
echo "  - The automation script handles everything else"
