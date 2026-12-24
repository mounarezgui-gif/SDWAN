"""Déploiement, état, test de connectivité et nettoyage de la topologie."""
import argparse
import os
import sys

from . import net
from .config import load

ROOT_BRIDGES_PREFIX = "br-"


def lan_bridge(site):
    return f"{ROOT_BRIDGES_PREFIX}{site.name}lan"


def wan_bridge(wan):
    return f"{ROOT_BRIDGES_PREFIX}{wan.name}"


def bridges(cfg):
    return ([lan_bridge(s) for s in cfg.sites.values()]
            + [wan_bridge(w) for w in cfg.wans.values()])


def attach(namespace, ifname, peer, bridge, address):
    """Paire veth : `ifname` dans le namespace, `peer` sur le bridge OVS."""
    net.run(["ip", "link", "add", peer, "type", "veth", "peer", "name", ifname,
             "netns", namespace])
    net.run(["ovs-vsctl", "add-port", bridge, peer])
    net.run(["ip", "link", "set", peer, "up"])
    net.run(["ip", "-n", namespace, "addr", "add", address, "dev", ifname])
    net.run(["ip", "-n", namespace, "link", "set", ifname, "up"])


def deploy(cfg):
    wanted = [n for s in cfg.sites.values() for n in (s.router, s.host)]
    existing = net.namespaces() & set(wanted)
    if existing:
        raise net.CommandError(f"Namespaces déjà présents {sorted(existing)} : "
                               "lancez d'abord scripts/cleanup.sh")
    for bridge in bridges(cfg):
        net.run(["ovs-vsctl", "--may-exist", "add-br", bridge])
        target = f"tcp:{cfg.controller['host']}:{cfg.controller['port']}"
        net.run(["ovs-vsctl", "set", "bridge", bridge, "protocols=OpenFlow13"])
        # standalone : le bridge continue de commuter si Ryu est arrêté.
        net.run(["ovs-vsctl", "set-fail-mode", bridge, "standalone"])
        net.run(["ovs-vsctl", "set-controller", bridge, target])
        net.run(["ip", "link", "set", bridge, "up"])

    for name in wanted:
        net.run(["ip", "netns", "add", name])
        net.run(["ip", "-n", name, "link", "set", "lo", "up"])

    for site in cfg.sites.values():
        length = site.lan.prefixlen
        attach(site.router, "lan0", f"v-{site.name}r-lan", lan_bridge(site),
               f"{site.gateway}/{length}")
        attach(site.host, "eth0", f"v-{site.name}h", lan_bridge(site),
               f"{site.host_ip}/{length}")
        net.run(["ip", "-n", site.host, "route", "add", "default", "via", site.gateway])
        for wan in cfg.wans.values():
            attach(site.router, wan.name, f"v-{site.name}r-w{wan.id}", wan_bridge(wan),
                   f"{wan.address(site)}/{wan.subnet.prefixlen}")
        # Le routage peut être brièvement asymétrique pendant un basculement.
        for key in ("net.ipv4.ip_forward=1", "net.ipv4.conf.all.rp_filter=0",
                    "net.ipv4.conf.default.rp_filter=0"):
            net.in_ns(site.router, "sysctl", "-qw", key)

    for a, b in cfg.links():
        for local, remote in ((a, b), (b, a)):
            for wan_name in cfg.wans:
                t = cfg.tunnel(wan_name, local, remote)
                ns = local.router
                options = ["type", cfg.overlay]
                if cfg.overlay == "vxlan":
                    options += ["id", str(t.vni), "dstport", str(cfg.vxlan_port),
                                "dev", wan_name]
                net.run(["ip", "-n", ns, "link", "add", t.ifname, *options,
                         "local", t.wan.address(local), "remote", t.wan.address(remote),
                         "ttl", "64"])
                net.run(["ip", "-n", ns, "addr", "add", f"{t.local_ip}/30", "dev", t.ifname])
                net.run(["ip", "-n", ns, "link", "set", t.ifname, "up"])
            primary = cfg.tunnel(cfg.primary, local, remote)
            net.replace_route(local.router, str(remote.lan), primary.remote_ip, primary.ifname)
    print("Topologie déployée.")


def cleanup(cfg):
    """Supprime uniquement les ressources décrites par la configuration (idempotent)."""
    present = net.namespaces()
    for site in cfg.sites.values():
        for name in (site.router, site.host):
            if name in present:
                net.run(["ip", "netns", "del", name])
        links = [f"v-{site.name}r-lan", f"v-{site.name}h"]
        links += [f"v-{site.name}r-w{w.id}" for w in cfg.wans.values()]
        for link in links:
            net.run(["ip", "link", "del", link], check=False)
    for bridge in bridges(cfg):
        net.run(["ovs-vsctl", "--if-exists", "del-br", bridge])
    print("Environnement nettoyé.")


def status(cfg):
    controller_status(cfg)
    for a, b in cfg.links():
        for local, remote in ((a, b), (b, a)):
            dev = net.route_device(local.router, str(remote.lan))
            print(f"{local.router} -> {remote.lan} via {dev or 'AUCUNE ROUTE'}")


def controller_status(cfg):
    out = net.run(["ovs-vsctl", "--bare", "--columns=is_connected", "list",
                   "controller"], check=False).stdout
    connected = out.split().count("true")
    print(f"Contrôleur Ryu : {connected}/{len(bridges(cfg))} bridges connectés")


def test_connectivity(cfg):
    """Matrice hôte à hôte ; retourne le nombre d'échecs."""
    failures = 0
    for source in cfg.sites.values():
        for target in cfg.sites.values():
            if source == target:
                continue
            loss, rtt = net.ping(source.host, target.host_ip, source.host_ip, 3, 0.2, 1)
            ok = loss < 100
            failures += not ok
            print(f"{source.host} -> {target.host} : {'OK' if ok else 'ECHEC'} "
                  f"(perte {loss:.0f} %, rtt {rtt} ms)")
    return failures


def main():
    parser = argparse.ArgumentParser(description="Topologie SD-WAN 3 sites")
    parser.add_argument("action", choices=["deploy", "cleanup", "status", "test"])
    args = parser.parse_args()
    if os.geteuid() != 0:
        sys.exit("Droits root requis (sudo).")
    try:
        cfg = load()
        if args.action == "test":
            sys.exit(1 if test_connectivity(cfg) else 0)
        {"deploy": deploy, "cleanup": cleanup, "status": status}[args.action](cfg)
    except (net.CommandError, ValueError) as exc:
        sys.exit(f"Erreur : {exc}")


if __name__ == "__main__":
    main()
