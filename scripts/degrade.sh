#!/usr/bin/env bash
# Usage : degrade.sh <s1|s2|s3> <wan1|wan2> [delai_ms] [perte_%]
set -euo pipefail
[[ $# -ge 2 && $1 =~ ^s[1-3]$ && $2 =~ ^wan[12]$ ]] || { sed -n 2p "$0"; exit 1; }
delay=${3:-200}; loss=${4:-0}
[[ $delay =~ ^[0-9]+$ && $loss =~ ^[0-9]+$ ]] || { echo "Valeurs entières attendues" >&2; exit 1; }
ip netns exec "$1r" tc qdisc replace dev "$2" root netem delay "${delay}ms" loss "${loss}%"
echo "$1 $2 : délai ${delay} ms, perte ${loss} %"
