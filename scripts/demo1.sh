
#!/usr/bin/env bash
# Démonstration complète SD-WAN :
# Agent à règles + OSPF + Agent intelligent + Agent IA
# Lancement : sudo bash scripts/demo_complet.sh

set -uo pipefail
cd "$(dirname "$0")/.."

[[ $EUID -eq 0 ]] || {
    echo "Lancez avec sudo."
    exit 1
}

if pgrep -f "sdwan[.]agent|agent_pro|agent_intelligent" >/dev/null; then
    echo "Un agent tourne déjà : arrêtez-le (Ctrl+C) puis relancez."
    exit 1
fi

M=$'\e[1;35m'
C=$'\e[1;36m'
G=$'\e[1;32m'
Y=$'\e[1;33m'
B=$'\e[1m'
N=$'\e[0m'

P=$(grep -q '^overlay: *gre' config/config.yaml && echo gre || echo vx)
OVERLAY=$([[ $P == gre ]] && echo GRE || echo VXLAN)

EV=logs/events.jsonl
AGENT=""
RYU=""
EXP=""
OSPF=""

export OLLAMA_MODEL=${OLLAMA_MODEL:-qwen2.5:1.5b}

# -------------------------------------------------------------------
# NETTOYAGE À LA FIN
# -------------------------------------------------------------------

finish(){
    echo
    echo "Nettoyage de la démonstration..."

    [[ -n $AGENT ]] && kill "$AGENT" 2>/dev/null
    [[ -n $RYU ]] && kill "$RYU" 2>/dev/null
    [[ -n $EXP ]] && kill "$EXP" 2>/dev/null

    if [[ $OSPF == "started" ]]; then
        echo "Arrêt d'OSPF..."
        scripts/ospf.sh stop
    fi

    scripts/restore.sh >/dev/null 2>&1

    echo "Nettoyage terminé."
}

trap finish EXIT
trap 'exit 130' INT TERM

# -------------------------------------------------------------------
# FONCTIONS
# -------------------------------------------------------------------

title(){
    printf '\n%s%s\n   %s\n%s%s\n\n' \
        "$M" \
        "══════════════════════════════════════════════════════" \
        "$1" \
        "══════════════════════════════════════════════════════" \
        "$N"
}

pause(){
    printf '\n%sAppuyez sur Entrée pour continuer...%s' "$Y" "$N"
    read -r _
}

run(){
    printf '%sCommande : sudo %s%s\n\n' "$C" "$*" "$N"
    "$@"
}

wait_action(){
    local start=$2 n=0

    for i in $(seq 1 150); do
        n=$(tail -n +$((start + 1)) "$EV" 2>/dev/null |
            grep -c "\"event\": \"$1\".*\"result\": \"success\"" || true)

        (( n >= 2 )) && {
            echo
            return 0
        }

        printf '.'
        sleep 1
    done

    echo
    return 1
}

events_since(){
    tail -n +$(($1 + 1)) "$EV" |
        grep -E '"event": "(degraded|failover|failback|no_healthy_path)"' |
        python3 -c '
import json, sys
for line in sys.stdin:
    e = json.loads(line)
    print("  {}  {:<9} {}  {} {}".format(
        e["time"][11:19],
        e["event"],
        e["link"],
        e.get("reason", ""),
        e.get("result", "")
    ))'
}

# -------------------------------------------------------------------
# PRÉPARATION
# -------------------------------------------------------------------

mkdir -p logs
touch "$EV"

echo
echo "${B}Préparation de l'environnement SD-WAN...${N}"

# Démarrage du contrôleur Ryu
if ! ss -ltn | grep -q ':6653 '; then
    scripts/controller.sh > logs/ryu.out 2>&1 &
    RYU=$!
    sleep 5
fi

# Déploiement de la topologie
if ! ip netns list | grep -q '^s1r'; then
    scripts/deploy.sh || exit 1
fi

# Restauration de l'environnement réseau
scripts/restore.sh >/dev/null

# Initialisation du WAN principal
python3 -c '
from sdwan.agent import Agent
from sdwan.config import load

cfg = load()
agent = Agent(cfg)

for a, b in cfg.links():
    agent.set_path(a, b, cfg.primary)
' || exit 1

# -------------------------------------------------------------------
# DÉMARRAGE AUTOMATIQUE D'OSPF
# -------------------------------------------------------------------

title "INITIALISATION DU ROUTAGE DYNAMIQUE OSPF"

echo "${B}Démarrage d'OSPF sur les trois routeurs...${N}"
echo

if scripts/ospf.sh start; then
    OSPF="started"

    echo "${G}OSPF démarré.${N}"
    echo "Attente de la convergence OSPF..."
    sleep 20

    echo
    echo "${B}État des voisins OSPF et des routes :${N}"

    scripts/ospf.sh status

else
    echo "${Y}ATTENTION : OSPF n'a pas démarré.${N}"
    echo "Vérifiez l'installation de FRR et la configuration."
    echo "La démonstration continuera sans OSPF."
fi

# -------------------------------------------------------------------
# MONITORING
# -------------------------------------------------------------------

(cd monitoring && docker compose up -d) ||
    echo "Grafana non démarré : la démo continue."

if ! ss -ltn | grep -q ':9101 '; then
    python3 -m sdwan.exporter > logs/exporter.out 2>&1 &
    EXP=$!
fi

# Chargement anticipé du modèle IA
curl -s http://localhost:11434/api/generate \
    -d "{\"model\":\"$OLLAMA_MODEL\",\"keep_alive\":\"60m\"}" \
    >/dev/null 2>&1 &

echo
echo "Grafana    : http://localhost:3000"
echo "Prometheus : http://localhost:9090/targets"
echo "Modèle IA  : $OLLAMA_MODEL"

pause

# ===================================================================
# PARTIE 1 : ARCHITECTURE
# ===================================================================

clear
title "PARTIE 1 : ARCHITECTURE DU RÉSEAU SD-WAN"

cat <<ART
${C}                   Contrôleur SDN (Ryu)
                       OpenFlow 1.3
                            |
                            |
          ┌─────────────────┼─────────────────┐${N}
${G}          ▼                 ▼                 ▼
    ┌───────────┐     ┌───────────┐     ┌───────────┐
    │  SITE 1   │     │  SITE 2   │     │  SITE 3   │
    │10.1.0.0/24│     │10.2.0.0/24│     │10.3.0.0/24│
    │  1 hôte   │     │  1 hôte   │     │  1 hôte   │
    │ 1 routeur │     │ 1 routeur │     │ 1 routeur │
    └─────┬─────┘     └─────┬─────┘     └─────┬─────┘${N}
${Y}          ├─────────────────┼─────────────────┤   WAN1 172.16.1.0/24
          └─────────────────┴─────────────────┘   WAN2 172.16.2.0/24

              Tunnels ${OVERLAY} sur les deux WAN${N}

${B}       Agent SD-WAN : mesure → décide → bascule → vérifie${N}
${B}       OSPF : routage dynamique et routes de secours${N}
ART

pause

# ===================================================================
# PARTIE 2 : CONFIGURATION DÉPLOYÉE
# ===================================================================

title "PARTIE 2 : CONFIGURATION DÉPLOYÉE"

echo "${B}Namespaces (routeurs et hôtes) :${N}"

ip netns list |
    awk '{print $1}' |
    grep -E '^s[1-3][rh]$' |
    sort |
    tr '\n' ' '

echo
echo
echo "${B}Interfaces du routeur s1r :${N}"

run ip -n s1r -br -4 addr

echo
echo "${B}Contrôleur et routes :${N}"

for _ in $(seq 1 20); do
    [[ $(scripts/status.sh) == *5/5* ]] && break
    sleep 1
done

scripts/status.sh

pause

# ===================================================================
# PARTIE 3 : ROUTAGE DYNAMIQUE OSPF
# ===================================================================

title "PARTIE 3 : ROUTAGE DYNAMIQUE OSPF"

if [[ $OSPF == "started" ]]; then

    echo "${G}OSPF est actif sur les trois routeurs.${N}"
    echo
    echo "${B}Protocole : OSPFv2${N}"
    echo "${B}Area : 0 (Backbone)${N}"
    echo "${B}Routeurs : s1r, s2r, s3r${N}"
    echo
    echo "${C}Voisins OSPF :${N}"

    scripts/ospf.sh status

    echo
    echo "${B}Les routeurs échangent leurs informations de routage.${N}"
    echo "OSPF calcule les routes disponibles entre les différents sites."

else

    echo "${Y}OSPF indisponible : cette partie est ignorée.${N}"

fi

pause

# ===================================================================
# PARTIE 4 : TESTS DE CONNECTIVITÉ
# ===================================================================

title "PARTIE 4 : TESTS DE CONNECTIVITÉ"

i=1

for pair in "1 2" "1 3" "2 3"; do

    read -r a b <<<"$pair"

    echo "${B}Test $i : Site $a → Site $b (10.$a.0.10 → 10.$b.0.10)${N}"

    run ip netns exec "s${a}h" ping -c 4 "10.$b.0.10"

    echo

    i=$((i + 1))
done

pause

# ===================================================================
# PARTIE 5 : BASCULEMENT AUTOMATIQUE
# ===================================================================

title "PARTIE 5 : BASCULEMENT AUTOMATIQUE PAR L'AGENT"

python3 -m sdwan.agent > logs/agent.out 2>&1 &
AGENT=$!

echo "${G}Agent démarré.${N} Première mesure..."
sleep 12

start=$(wc -l < "$EV")
t0=$(date +%s)

echo
echo "${B}Panne simulée : 250 ms de latence sur le WAN1 du site 1${N}"

run scripts/degrade.sh s1 wan1 250 0

printf "L'agent surveille"

if wait_action failover "$start"; then

    echo "${G}✔ Basculement vers WAN2 en $(( $(date +%s) - t0 )) s${N}"

else

    echo "${Y}Pas de basculement : voir logs/agent.out${N}"

fi

events_since "$start"

echo
run ip -n s1r route

echo
run ip netns exec s1h ping -c 4 10.2.0.10

pause

# ===================================================================
# PARTIE 6 : RETOUR AU LIEN PRINCIPAL
# ===================================================================

title "PARTIE 6 : RETOUR AU LIEN PRINCIPAL"

start=$(wc -l < "$EV")
t0=$(date +%s)

run scripts/restore.sh

printf "L'agent attend 5 cycles stables"

if wait_action failback "$start"; then

    echo "${G}✔ Retour sur WAN1 en $(( $(date +%s) - t0 )) s${N}"

else

    echo "${Y}Pas de retour : voir logs/agent.out${N}"

fi

events_since "$start"

echo
run ip -n s1r route

pause

# ===================================================================
# PARTIE 7 : AGENT INTELLIGENT
# ===================================================================

title "PARTIE 7 : AGENT AMÉLIORÉ, DÉGRADATION MOYENNE"

kill "$AGENT" 2>/dev/null
wait "$AGENT" 2>/dev/null || true

AGENT=""

python3 agent_intelligent.py > logs/agent.out 2>&1 &
AGENT=$!

echo "Cette fois +100 ms : sous le seuil de 150 ms,"
echo "l'ancien agent ne bougerait pas."

sleep 12

start=$(wc -l < "$EV")

run scripts/degrade.sh s1 wan1 100 0

printf "L'agent analyse les routes"

if wait_action failover "$start"; then

    echo "${G}✔ Il choisit WAN2, nettement meilleure${N}"

else

    echo "${Y}Pas de basculement : voir logs/agent.out${N}"

fi

events_since "$start"

pause

# ===================================================================
# PARTIE 8 : DIALOGUE AVEC L'AGENT IA
# ===================================================================

title "PARTIE 8 : DIALOGUE AVEC L'AGENT IA"

echo "Exemples de commandes :"
echo
echo "  état"
echo "  Pourquoi s1-s2 utilise wan2 ?"
echo
echo "Tapez quitter pour continuer."

kill "$AGENT" 2>/dev/null
wait "$AGENT" 2>/dev/null || true

AGENT=""

python3 agent_pro.py

# ===================================================================
# PARTIE 9 : RÉPARATION
# ===================================================================

title "PARTIE 9 : RÉPARATION ET RETOUR AU WAN PRINCIPAL"

python3 agent_intelligent.py > logs/agent.out 2>&1 &
AGENT=$!

start=$(wc -l < "$EV")

run scripts/restore.sh

printf "L'agent vérifie que WAN1 reste stable"

if wait_action failback "$start"; then

    echo "${G}✔ Retour sur WAN1${N}"

else

    echo "${Y}Pas de retour : voir logs/agent.out${N}"

fi

events_since "$start"

echo
echo "Montrez les courbes dans Grafana."

pause

# ===================================================================
# FIN
# ===================================================================

title "FIN DE LA DÉMONSTRATION"

echo "${G}Démonstration terminée.${N}"
echo
echo "Technologies présentées :"
echo "  - VXLAN / GRE"
echo "  - Open vSwitch"
echo "  - Ryu SDN Controller"
echo "  - OpenFlow 1.3"
echo "  - OSPF / FRRouting"
echo "  - Agent SD-WAN autonome"
echo "  - Agent intelligent"
echo "  - Agent IA avec Ollama"
echo "  - Prometheus et Grafana"
echo
echo "La topologie reste déployée."
echo "Pour la supprimer : sudo bash scripts/cleanup.sh"
echo
echo "Appuyez sur Entrée pour terminer et nettoyer les processus."

pause
