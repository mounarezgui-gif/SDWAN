"""Agent SD-WAN : collecte, décision, action, vérification, journalisation."""
import argparse
import json
import os
import signal
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from . import net, policy
from .config import ROOT, load

EVENTS = ROOT / "logs" / "events.jsonl"
STATE = ROOT / "state" / "agent_state.json"


def now():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


class Agent:
    def __init__(self, cfg, dry_run=False, events=EVENTS, state_file=STATE):
        self.cfg = cfg
        self.dry_run = dry_run
        self.events = Path(events)
        self.state_file = Path(state_file)
        self.states = {self.key(a, b): policy.LinkState() for a, b in cfg.links()}
        self.switches = {key: 0 for key in self.states}

    @staticmethod
    def key(a, b):
        return f"{a.name}-{b.name}"

    def log(self, event, **fields):
        record = {"time": now(), "event": event, "dry_run": self.dry_run, **fields}
        self.events.parent.mkdir(parents=True, exist_ok=True)
        with self.events.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        print(f"{record['time']} {event} " +
              " ".join(f"{k}={v}" for k, v in fields.items() if k != "measures"), flush=True)

    def measure(self, a, b, wan):
        """Sonde un chemin ; il doit exister aux deux extrémités."""
        t = self.cfg.tunnel(wan, a, b)
        peer = self.cfg.tunnel(wan, b, a)
        if not (net.interface_exists(a.router, t.ifname)
                and net.interface_exists(b.router, peer.ifname)):
            return policy.Measure(100.0, None, present=False)
        p = self.cfg.agent
        loss, rtt = net.ping(a.router, t.remote_ip, t.ifname,
                             p["ping_count"], p["ping_interval"], p["ping_timeout"])
        return policy.Measure(loss, rtt)

    def current_wan(self, a, b):
        """WAN lu dans les tables de routage ; None si incohérent ou absent."""
        found = set()
        for local, remote in ((a, b), (b, a)):
            dev = net.route_device(local.router, str(remote.lan))
            found.add(next((w for w in self.cfg.wans
                            if self.cfg.tunnel(w, local, remote).ifname == dev), None))
        return found.pop() if len(found) == 1 else None

    def set_path(self, a, b, wan):
        ends = [self.cfg.tunnel(wan, a, b), self.cfg.tunnel(wan, b, a)]
        for t in ends:  # tout vérifier avant de modifier quoi que ce soit
            if t.local.router not in net.namespaces():
                raise net.CommandError(f"namespace absent : {t.local.router}")
            if not net.interface_exists(t.local.router, t.ifname):
                raise net.CommandError(f"interface absente : {t.local.router}/{t.ifname}")
        for t in ends:
            net.replace_route(t.local.router, str(t.remote.lan), t.remote_ip, t.ifname)

    def verify(self, a, b, wan):
        if self.current_wan(a, b) != wan:
            return False
        p = self.cfg.agent
        loss, _ = net.ping(a.router, b.gateway, a.gateway,
                           p["ping_count"], p["ping_interval"], p["ping_timeout"])
        return loss <= p["max_loss_pct"]

    def apply(self, a, b, previous, target):
        """Bascule puis vérifie ; restaure l'ancien chemin en cas d'échec."""
        try:
            self.set_path(a, b, target)
            if self.verify(a, b, target):
                return "success"
            error = "vérification de connectivité échouée"
        except net.CommandError as exc:
            error = str(exc)
        try:
            self.set_path(a, b, previous)
            return f"failed: {error} (retour à {previous})"
        except net.CommandError as exc:
            return f"failed: {error} ; restauration impossible : {exc}"

    def handle_link(self, a, b, measures):
        key = self.key(a, b)
        active = self.current_wan(a, b)
        if active is None:
            # Routes absentes ou asymétriques : réaligner sur un chemin sain.
            healthy = [w for w in sorted(self.cfg.wans, key=lambda w: w != self.cfg.primary)
                       if measures[w].healthy(self.cfg.agent)]
            result = "dry-run" if self.dry_run else "no_healthy_path"
            if healthy and not self.dry_run:
                try:
                    self.set_path(a, b, healthy[0])
                    active, result = healthy[0], "success"
                except net.CommandError as exc:
                    result = f"failed: {exc}"
            self.log("route_repair", link=key, result=result)
            return active

        decision = policy.decide(self.states[key], active, self.cfg.primary,
                                 self.cfg.other_wan(active), measures, self.cfg.agent)
        data = {w: asdict(m) for w, m in measures.items()}
        for wan, m in measures.items():
            if not m.present:
                self.log("tunnel_missing", link=key, wan=wan)

        if decision.action in ("failover", "failback"):
            if self.dry_run:
                result = "dry-run"
            else:
                result = self.apply(a, b, active, decision.target)
                if result == "success":
                    active = decision.target
                    self.switches[key] += 1
                    self.states[key] = policy.LinkState()
                elif decision.action == "failback":
                    # Retour raté : exiger à nouveau des cycles stables.
                    self.states[key].recovery_cycles = 0
            self.log(decision.action, link=key, target=decision.target,
                     reason=decision.reason, result=result, measures=data)
        elif decision.action == "no_healthy_path" or decision.reason.startswith("dégradation"):
            self.log(decision.action if decision.action != "keep" else "degraded",
                     link=key, active=active, reason=decision.reason, measures=data)
        return active

    def cycle(self):
        jobs = [(a, b, w) for a, b in self.cfg.links() for w in self.cfg.wans]
        with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
            results = list(pool.map(lambda j: self.measure(*j), jobs))
        measured = {}
        for (a, b, wan), m in zip(jobs, results):
            measured.setdefault((a, b), {})[wan] = m

        snapshot = {"time": now(), "timestamp": time.time(), "links": {}}
        for (a, b), measures in measured.items():
            key = self.key(a, b)
            try:
                active = self.handle_link(a, b, measures)
            except net.CommandError as exc:
                active = None
                self.log("error", link=key, error=str(exc))
            snapshot["links"][key] = {
                "active": active,
                "switches": self.switches[key],
                "paths": {w: {**asdict(m), "healthy": m.healthy(self.cfg.agent)}
                          for w, m in measures.items()},
            }
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(snapshot, indent=2), encoding="utf-8")
        tmp.replace(self.state_file)  # écriture atomique pour l'exporter
        return snapshot


def main():
    parser = argparse.ArgumentParser(description="Agent SD-WAN autonome")
    parser.add_argument("--dry-run", action="store_true", help="décider sans modifier les routes")
    parser.add_argument("--once", action="store_true", help="un seul cycle")
    args = parser.parse_args()
    if os.geteuid() != 0:
        sys.exit("Droits root requis (sudo).")
    cfg = load()
    agent = Agent(cfg, dry_run=args.dry_run)
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    agent.log("agent_started")
    while not stop.is_set():
        started = time.monotonic()
        try:
            agent.cycle()
        except Exception as exc:  # l'agent ne doit pas s'arrêter sur une erreur de cycle
            agent.log("error", error=repr(exc))
        if args.once:
            break
        stop.wait(max(0, cfg.agent["interval_seconds"] - (time.monotonic() - started)))
    agent.log("agent_stopped")


if __name__ == "__main__":
    main()
