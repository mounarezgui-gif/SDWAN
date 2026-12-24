#!/usr/bin/env bash
# OSPF (FRRouting) sur s1r, s2r, s3r.  sudo bash scripts/ospf.sh start|status|secours|stop
set -uo pipefail
cd "$(dirname "$0")/.."
[[ $EUID -eq 0 ]] || { echo "Lancez avec sudo." >&2; exit 1; }
FRR=/usr/lib/frr
RUN=/run/frr-sdwan
ROUTERS="s1r s2r s3r"

stop(){
  local f
  for f in $RUN/*/ospfd.pid $RUN/*/zebra.pid; do
    [[ -f $f ]] && kill "$(cat "$f")" 2>/dev/null && sleep 0.5
  done
  rm -rf "$RUN"
}

config(){ # numéro du site
  local i=$1 ifc w
  printf 'hostname s%sr\n' "$i"
  for ifc in $(ip -n "s${i}r" -o link show | grep -oE 'vx[12]-s[0-9]' | sort -u); do
    w=${ifc:2:1}
    printf 'interface %s\n ip ospf network point-to-point\n ip ospf cost %s0\n ip ospf hello-interval 2\n ip ospf dead-interval 8\n' "$ifc" "$w"
  done
  printf 'router ospf\n ospf router-id 10.%s.0.1\n passive-interface lan0\n network 10.%s.0.0/24 area 0\n network 10.255.0.0/16 area 0\n' "$i" "$i"
}

start(){
  [[ -x $FRR/ospfd ]] || { echo "FRR absent : sudo apt install frr" >&2; exit 1; }
  ip netns list | grep -q '^s1r' || { echo "Topologie absente : lancez deploy.sh" >&2; exit 1; }

  stop

  local r d i

  for r in $ROUTERS; do
    d=$RUN/$r
    i=${r:1:1}

    mkdir -p "$d"
    config "$i" > "$d/ospfd.conf"
    : > "$d/zebra.conf"

    chown -R frr:frr "$RUN"
    chmod 755 "$RUN" "$d"
    chmod 644 "$d/ospfd.conf" "$d/zebra.conf"

    ip netns exec "$r" $FRR/zebra -d \
      -f "$d/zebra.conf" \
      -i "$d/zebra.pid" \
      -z "$d/zserv.api" \
      --vty_socket "$d" || exit 1

    sleep 1

    ip netns exec "$r" $FRR/ospfd -d \
      -f "$d/ospfd.conf" \
      -i "$d/ospfd.pid" \
      -z "$d/zserv.api" \
      --vty_socket "$d" || exit 1

    echo "FRR lancé sur $r"
  done

  echo "OSPF démarré. Attendez 20 secondes puis vérifiez les voisins."
}

status(){
  local r
  for r in $ROUTERS; do
    echo "===== $r : voisins OSPF ====="
    vtysh --vty_socket "$RUN/$r" -c "show ip ospf neighbor"
  done
  echo "===== s1r : routes calculées par OSPF ====="
  vtysh --vty_socket "$RUN/s1r" -c "show ip ospf route"
}

# Retire la route de l'agent entre s1 et s2 pour voir OSPF prendre le relais.
secours(){
  echo "Avant :";  ip -n s1r route show 10.2.0.0/24
  ip -n s1r route del 10.2.0.0/24 metric 0
  ip -n s2r route del 10.1.0.0/24 metric 0
  sleep 3
  echo "Route de l'agent retirée, OSPF prend le relais :"
  ip -n s1r route show 10.2.0.0/24
  ip netns exec s1h ping -c 3 10.2.0.10
  python3 -c '
from sdwan.agent import Agent
from sdwan.config import load
cfg = load()
Agent(cfg).set_path(*cfg.links()[0], cfg.primary)
'
  echo "Route de l'agent remise :"; ip -n s1r route show 10.2.0.0/24
}

case "${1:-}" in
  start) start ;;
  status) status ;;
  secours) secours ;;
  stop) stop; echo "OSPF arrêté." ;;
  *) echo "Usage : $0 start|status|secours|stop" ;;
esac
