#!/usr/bin/env bash
# Scénarios T01 à T07 sur la VM : sudo tests/run_scenarios.sh
# Déploie puis SUPPRIME la topologie. Résultats dans logs/.
set -uo pipefail
cd "$(dirname "$0")/.."
[[ $EUID -eq 0 ]] || { echo "Lancez avec sudo." >&2; exit 1; }
fails=0; AGENT=""
EV=logs/events.jsonl
P=$(grep -q '^overlay: *gre' config/config.yaml && echo gre || echo vx)
RYU=""
check(){ if eval "$2"; then echo "PASS $1"; else echo "FAIL $1"; fails=$((fails+1)); fi; }
dev(){ ip -n s1r route show 10.2.0.0/24 | grep -o 'dev [^ ]*' | cut -d' ' -f2; }
# Attend N actions réussies (s1 a deux liaisons : s1-s2 et s1-s3).
count(){ grep -c "\"event\": \"$1\".*\"result\": \"success\"" $EV; }
wait_ok(){ for _ in $(seq 1 150); do (( $(count $1) >= $2 )) && return 0; sleep 1; done; return 1; }
finish(){ [[ -n $AGENT ]] && kill "$AGENT" 2>/dev/null; [[ -n $RYU ]] && kill "$RYU" 2>/dev/null; wait 2>/dev/null; }
trap finish EXIT

scripts/cleanup.sh >/dev/null
if ! ss -ltn | grep -q ':6653 '; then
  scripts/controller.sh > logs/ryu.out 2>&1 & RYU=$!
  sleep 5
fi
scripts/deploy.sh || exit 1
: > $EV
sleep 2
for _ in $(seq 1 30); do [[ $(scripts/status.sh) == *5/5* ]] && break; sleep 1; done
check "T00 bridges connectés à Ryu (OpenFlow 1.3)" '[[ $(scripts/status.sh) == *5/5* ]]'
check "T00 flux installés par Ryu" 'ping_ok(){ ip netns exec s1h ping -c2 -W1 10.1.0.1 >/dev/null; }; ping_ok; [[ $(ovs-ofctl -O OpenFlow13 dump-flows br-s1lan) == *dl_dst* ]]'
check "T01 connectivité nominale" 'scripts/test_connectivity.sh && [[ $(dev) == ${P}1-s2 ]]'
python3 -m sdwan.agent > logs/agent.out 2>&1 & AGENT=$!
sleep 12

t0=$(date +%s)
scripts/degrade.sh s1 wan1 250 0
check "T02 dégradation détectée et T03 basculement" 'wait_ok failover 2 && [[ $(dev) == ${P}2-s2 ]]'
echo "Délai de basculement : $(( $(date +%s) - t0 )) s" | tee logs/delais.txt
check "T03 connectivité sur WAN2" 'scripts/test_connectivity.sh'

t0=$(date +%s)
scripts/restore.sh
check "T04 retour au principal" 'wait_ok failback 2 && [[ $(dev) == ${P}1-s2 ]]'
echo "Délai de retour : $(( $(date +%s) - t0 )) s" | tee -a logs/delais.txt

before=$(grep -cE '"event": "(failover|failback)"' $EV)
scripts/degrade.sh s1 wan1 0 100; scripts/degrade.sh s1 wan2 0 100
sleep 40
after=$(grep -cE '"event": "(failover|failback)"' $EV)
check "T05 aucun chemin sain, aucun basculement" \
  '[[ $before == $after ]] && grep -q no_healthy_path $EV'
scripts/restore.sh
sleep 15

ip -n s1r link del ${P}2-s2
sleep 25
check "T06 tunnel absent journalisé, route conservée" \
  'grep -q tunnel_missing $EV && [[ $(dev) == ${P}1-s2 ]]'

finish; AGENT=""
scripts/cleanup.sh
check "T07 nettoyage" '! ip netns list | grep -qE "^s[1-3][rh]" && ! ovs-vsctl list-br | grep -qE "^br-(s[1-3]lan|wan[12])$"'
echo "Échecs : $fails"
exit $((fails > 0))
