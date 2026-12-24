#!/usr/bin/env bash
# Démarre le contrôleur Ryu (à laisser ouvert dans un terminal).
set -euo pipefail
cd "$(dirname "$0")/.."
RYU=${RYU_MANAGER:-/opt/ryu-venv/bin/ryu-manager}
[[ -x $RYU ]] || { echo "Ryu absent : lancez scripts/install.sh" >&2; exit 1; }
exec "$RYU" --ofp-listen-host 127.0.0.1 --ofp-tcp-listen-port 6653 controller/sdwan_switch.py
