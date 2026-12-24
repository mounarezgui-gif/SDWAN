#!/usr/bin/env bash
# Options : --dry-run, --once
set -euo pipefail
cd "$(dirname "$0")/.."
exec python3 -m sdwan.agent "$@"
