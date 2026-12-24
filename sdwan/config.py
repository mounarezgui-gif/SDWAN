"""Chargement et validation de la configuration, plan d'adressage dérivé."""
import ipaddress
import itertools
from dataclasses import dataclass
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = ROOT / "config" / "config.yaml"


@dataclass(frozen=True)
class Site:
    name: str
    id: int
    lan: ipaddress.IPv4Network

    @property
    def router(self):
        return f"{self.name}r"

    @property
    def host(self):
        return f"{self.name}h"

    @property
    def gateway(self):
        return str(self.lan.network_address + 1)

    @property
    def host_ip(self):
        return str(self.lan.network_address + 10)


@dataclass(frozen=True)
class Wan:
    name: str
    id: int
    subnet: ipaddress.IPv4Network

    def address(self, site):
        return str(self.subnet.network_address + site.id)


@dataclass(frozen=True)
class Tunnel:
    """Extrémité d'un tunnel, vue depuis le site `local`."""
    wan: Wan
    local: Site
    remote: Site
    local_ip: str
    remote_ip: str
    kind: str = "vxlan"

    @property
    def ifname(self):
        prefix = "vx" if self.kind == "vxlan" else "gre"
        return f"{prefix}{self.wan.id}-{self.remote.name}"

    @property
    def vni(self):
        low, high = sorted((self.local.id, self.remote.id))
        return int(f"{self.wan.id}{low}{high}")


class Config:
    def __init__(self, data):
        self.sites = {n: Site(n, v["id"], ipaddress.ip_network(v["lan"]))
                      for n, v in data["sites"].items()}
        self.wans = {n: Wan(n, v["id"], ipaddress.ip_network(v["subnet"]))
                     for n, v in data["wans"].items()}
        self.tunnel_prefix = str(data["tunnel_prefix"])
        self.primary = data["primary_wan"]
        self.agent = data["agent"]
        self.overlay = data.get("overlay", "vxlan")
        self.vxlan_port = int(data.get("vxlan_port", 4789))
        self.controller = data["controller"]
        self.validate()

    def validate(self):
        if self.overlay not in ("vxlan", "gre"):
            raise ValueError("overlay doit valoir vxlan ou gre")
        if self.primary not in self.wans or len(self.wans) != 2:
            raise ValueError("Il faut exactement deux WAN, dont primary_wan")
        for group in (self.sites, self.wans):
            ids = [x.id for x in group.values()]
            if len(ids) != len(set(ids)) or not all(1 <= i <= 9 for i in ids):
                raise ValueError("Les id doivent être uniques et compris entre 1 et 9")
        for name in self.sites:
            if len(name) > 4 or not name.isalnum():
                raise ValueError(f"Nom de site invalide : {name}")
        networks = [s.lan for s in self.sites.values()]
        networks += [w.subnet for w in self.wans.values()]
        for a, b in self.links():
            for wan in self.wans.values():
                networks.append(self.tunnel_network(wan, a, b))
        for x, y in itertools.combinations(networks, 2):
            if x.overlaps(y):
                raise ValueError(f"Chevauchement d'adresses : {x} et {y}")

    def links(self):
        ordered = sorted(self.sites.values(), key=lambda s: s.id)
        return list(itertools.combinations(ordered, 2))

    def tunnel_network(self, wan, a, b):
        low, high = sorted((a.id, b.id))
        return ipaddress.ip_network(f"{self.tunnel_prefix}.{wan.id}{low}{high}.0/30")

    def tunnel(self, wan_name, local, remote):
        wan = self.wans[wan_name]
        net = self.tunnel_network(wan, local, remote)
        first, second = str(net.network_address + 1), str(net.network_address + 2)
        lip, rip = (first, second) if local.id < remote.id else (second, first)
        return Tunnel(wan, local, remote, lip, rip, self.overlay)

    def other_wan(self, wan_name):
        return next(n for n in self.wans if n != wan_name)


def load(path=DEFAULT_CONFIG):
    with open(path, encoding="utf-8") as handle:
        return Config(yaml.safe_load(handle))
