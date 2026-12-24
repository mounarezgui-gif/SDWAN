# SD-WAN multi-sites : VXLAN, Ryu (OpenFlow 1.3) et agent autonome

Équipe : Mouna Rezgui et Maram Bahri. Cible : Ubuntu Server 24.04 dans VMware.
## 🎥 Project Demo

Watch the demonstration of our **AI-powered SD-WAN project**, showcasing the multi-site VXLAN architecture, Ryu SDN controller, network monitoring, and intelligent WAN failover.

[▶️ Watch the SD-WAN Demo on Vimeo](https://vimeo.com/1257813999)
## Installation et lancement

    unzip sdwan-vxlan-ryu.zip && cd sdwan-vxlan-ryu
    sudo bash scripts/install.sh
    sudo bash scripts/controller.sh       # terminal 1 : Ryu, à laisser ouvert
    sudo bash scripts/deploy.sh           # terminal 2
    sudo bash scripts/test_connectivity.sh
    sudo bash scripts/agent.sh            # --dry-run pour ne rien modifier

Dans un second terminal :

    sudo bash scripts/exporter.sh         # http://localhost:9101/metrics

## Démonstration guidée

    sudo bash scripts/demo.sh             # arrêtez d'abord l'agent ; Entrée pour avancer

## Démonstration d'un basculement

    sudo bash scripts/degrade.sh s1 wan1 250 0    # 250 ms de délai
    sudo bash scripts/status.sh                   # routes actives
    sudo bash scripts/restore.sh                  # retour après 5 cycles sains
    tail -f logs/events.jsonl

## Tests

    python3 -m unittest discover -s tests -v      # logique, sans root
    sudo bash tests/run_scenarios.sh              # Ryu + T01 à T07 ; supprime la topologie à la fin

## Supervision (facultatif, Docker requis)

    sudo apt install docker.io docker-compose-v2
    cd monitoring && sudo docker compose up -d

Grafana : http://IP_VM:3000 (admin / admin, à changer), tableau « SD-WAN 3 sites ».
Prometheus : http://IP_VM:9090. Les services écoutent sur le réseau de la VM :
à réserver au laboratoire.

## Vérifier VXLAN et OpenFlow

    sudo ip netns exec s1r ip -d link show type vxlan
    sudo ovs-ofctl -O OpenFlow13 dump-flows br-s1lan
    sudo bash scripts/status.sh           # bridges connectés à Ryu et routes

## Nettoyage

    sudo bash scripts/cleanup.sh

Les paramètres se trouvent dans `config/config.yaml`. Arrêtez l'agent et nettoyez avant de les modifier.

## Dépannage

| Symptôme | Action |
|---|---|
| `ovs-vsctl` ne répond pas | `sudo systemctl restart openvswitch-switch` |
| `0/5 bridges connectés` | vérifier que `scripts/controller.sh` tourne |
| `Specified qdisc kind is unknown` | `sudo apt install linux-modules-extra-$(uname -r)` |
| `Namespaces déjà présents` | `sudo bash scripts/cleanup.sh` |
| Exporter en erreur 503 | lancer l'agent au moins un cycle |
| Tunnel supprimé après T06 | nettoyer puis redéployer |

