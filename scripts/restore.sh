#!/usr/bin/env bash
# Usage : restore.sh            (supprime toutes les dégradations)
set -uo pipefail
for s in s1 s2 s3; do
  for w in wan1 wan2; do
    ip netns exec "${s}r" tc qdisc del dev "$w" root 2>/dev/null
  done
done
echo "Liens WAN rétablis."
