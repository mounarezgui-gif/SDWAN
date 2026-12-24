#!/usr/bin/env bash
# Démonstration guidée : sudo bash scripts/demo.sh
set -uo pipefail
cd "$(dirname "$0")/.."
[[ $EUID -eq 0 ]] || { echo "Lancez avec sudo." >&2; exit 1; }
if pgrep -f "sdwan[.]agent" >/dev/null; then
  echo "Un agent tourne déjà : arrêtez-le (Ctrl+C) puis relancez." >&2; exit 1
fi

M=$'\e[1;35m'; C=$'\e[1;36m'; G=$'\e[1;32m'; Y=$'\e[1;33m'; B=$'\e[1m'; N=$'\e[0m'
P=$(grep -q '^overlay: *gre' config/config.yaml && echo gre || echo vx)
OVERLAY=$([[ $P == gre ]] && echo GRE || echo VXLAN)
EV=logs/events.jsonl
AGENT=""; RYU=""

finish(){
  [[ -n $AGENT ]] && kill "$AGENT" 2>/dev/null
  [[ -n $RYU ]] && kill "$RYU" 2>/dev/null
  scripts/restore.sh >/dev/null 2>&1
}
trap finish EXIT
trap 'exit 130' INT TERM

title(){ printf '\n%s%s\n   %s\n%s%s\n\n' "$M" "══════════════════════════════════════════════════════" "$1" "══════════════════════════════════════════════════════" "$N"; }
pause(){ printf '\n%sAppuyez sur Entrée pour continuer...%s' "$Y" "$N"; read -r _; }
run(){ printf '%sCommande : sudo %s%s\n\n' "$C" "$*" "$N"; "$@"; }

# Attend que les deux liaisons de s1 aient réussi l'action demandée.
wait_action(){
  local start=$2 n=0
  for i in $(seq 1 150); do
    n=$(tail -n +$((start + 1)) $EV 2>/dev/null | grep -c "\"event\": \"$1\".*\"result\": \"success\"")
    (( n >= 2 )) && { echo; return 0; }
    printf '.'; sleep 1
  done
  echo; return 1
}
events_since(){
  tail -n +$(($1 + 1)) $EV | grep -E '"event": "(degraded|failover|failback|no_healthy_path)"' |
    python3 -c '
import json, sys
for line in sys.stdin:
    e = json.loads(line)
    print("  {}  {:<9} {}  {} {}".format(e["time"][11:19], e["event"], e["link"],
          e.get("reason", ""), e.get("result", "")))'
}

# --- Préparation -----------------------------------------------------------
mkdir -p logs; touch $EV
if ! ss -ltn | grep -q ':6653 '; then
  scripts/controller.sh > logs/ryu.out 2>&1 & RYU=$!
  sleep 5
fi
if ! ip netns list | grep -q '^s1r'; then
  scripts/deploy.sh || exit 1
fi
scripts/restore.sh >/dev/null

clear
title "PARTIE 1 : ARCHITECTURE DU RÉSEAU SD-WAN"
cat <<ART
${C}                   Contrôleur SDN (Ryu)
                       OpenFlow 1.3
                            │
                            │  pilote les bridges Open vSwitch
          ┌─────────────────┼─────────────────┐${N}
${G}          ▼                 ▼                 ▼
    ┌───────────┐     ┌───────────┐     ┌───────────┐
    │  SITE 1   │     │  SITE 2   │     │  SITE 3   │
    │10.1.0.0/24│     │10.2.0.0/24│     │10.3.0.0/24│
    │  1 hôte   │     │  1 hôte   │     │  1 hôte   │
    │ 1 routeur │     │ 1 routeur │     │ 1 routeur │
    └─────┬─────┘     └─────┬─────┘     └─────┬─────┘${N}
${Y}          ├─────────────────┼─────────────────┤   WAN1  172.16.1.0/24
          └─────────────────┴─────────────────┘   WAN2  172.16.2.0/24
              Tunnels ${OVERLAY} en maillage sur les deux WAN${N}

${B}    Agent SD-WAN autonome : mesure → décide → bascule → vérifie${N}
ART
pause

title "PARTIE 2 : CONFIGURATION DÉPLOYÉE"
echo "${B}Namespaces (routeurs et hôtes) :${N}"
ip netns list | awk '{print $1}' | grep -E '^s[1-3][rh]$' | sort | tr '\n' ' '; echo
echo; echo "${B}Interfaces du routeur s1r :${N}"
run ip -n s1r -br -4 addr
echo; echo "${B}Contrôleur et routes :${N}"
for _ in $(seq 1 20); do [[ $(scripts/status.sh) == *5/5* ]] && break; sleep 1; done
scripts/status.sh
pause

title "PARTIE 3 : TESTS DE CONNECTIVITÉ"
i=1
for pair in "1 2" "1 3" "2 3"; do
  read -r a b <<<"$pair"
  echo "${B}Test $i : Site $a → Site $b (10.$a.0.10 → 10.$b.0.10)${N}"
  run ip netns exec "s${a}h" ping -c 4 "10.$b.0.10"
  echo; i=$((i + 1))
done
pause

title "PARTIE 4 : BASCULEMENT AUTOMATIQUE PAR L'AGENT"
python3 -m sdwan.agent > logs/agent.out 2>&1 & AGENT=$!
echo "${G}Agent démarré.${N} Première mesure..."
sleep 12

start=$(wc -l < $EV); t0=$(date +%s)
echo; echo "${B}Panne simulée : 250 ms de latence sur le WAN1 du site 1${N}"
run scripts/degrade.sh s1 wan1 250 0
printf "L'agent surveille"
if wait_action failover "$start"; then
  echo "${G}✔ Basculement vers WAN2 en $(( $(date +%s) - t0 )) s${N}"
else
  echo "${Y}Pas de basculement : voir logs/agent.out${N}"
fi
events_since "$start"
echo; run ip -n s1r route
echo; run ip netns exec s1h ping -c 4 10.2.0.10
pause

title "PARTIE 5 : RETOUR AU LIEN PRINCIPAL"
start=$(wc -l < $EV); t0=$(date +%s)
run scripts/restore.sh
printf "L'agent attend 5 cycles stables"
if wait_action failback "$start"; then
  echo "${G}✔ Retour sur WAN1 en $(( $(date +%s) - t0 )) s${N}"
else
  echo "${Y}Pas de retour : voir logs/agent.out${N}"
fi
events_since "$start"
echo; run ip -n s1r route

title "FIN DE LA DÉMONSTRATION"
echo "La topologie reste déployée. Pour la supprimer : sudo bash scripts/cleanup.sh"
