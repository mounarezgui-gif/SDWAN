#!/usr/bin/env bash
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "Lancez avec sudo." >&2; exit 1; }
apt-get update
apt-get install -y iproute2 openvswitch-switch iputils-ping python3 python3-yaml python3-venv curl
systemctl enable --now openvswitch-switch
modprobe vxlan
modprobe ip_gre

# Ryu n'est plus maintenu : environnement isolé, versions figées et un correctif.
python3 -m venv /opt/ryu-venv
/opt/ryu-venv/bin/pip install "setuptools<68" wheel
/opt/ryu-venv/bin/pip install --no-build-isolation ryu==4.34 eventlet==0.36.1
wsgi=$(echo /opt/ryu-venv/lib/python3*/site-packages/ryu/app/wsgi.py)
sed -i 's/^from eventlet.wsgi import ALREADY_HANDLED$/ALREADY_HANDLED = []/' "$wsgi"
/opt/ryu-venv/bin/ryu-manager --version
modprobe sch_netem || { echo "sch_netem absent : installez linux-modules-extra-$(uname -r)" >&2; exit 1; }
echo "Installation terminée."
