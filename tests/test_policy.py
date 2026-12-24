import tempfile
import unittest
from pathlib import Path
from unittest import mock

from sdwan import agent, config, net, policy
from sdwan.exporter import render

P = {"max_latency_ms": 150, "max_loss_pct": 20,
     "consecutive_bad_cycles": 2, "primary_recovery_cycles": 5}
GOOD, BAD = policy.Measure(0, 10), policy.Measure(100, None)


def step(state, active, m1, m2):
    other = "wan2" if active == "wan1" else "wan1"
    return policy.decide(state, active, "wan1", other, {"wan1": m1, "wan2": m2}, P)


class PolicyTest(unittest.TestCase):
    def test_failover_after_two_bad_cycles(self):
        s = policy.LinkState()
        self.assertEqual(step(s, "wan1", BAD, GOOD).action, "keep")
        self.assertEqual(step(s, "wan1", BAD, GOOD).action, "failover")

    def test_failback_after_five_stable_cycles(self):
        s = policy.LinkState()
        actions = [step(s, "wan2", GOOD, GOOD).action for _ in range(5)]
        self.assertEqual(actions, ["keep"] * 4 + ["failback"])

    def test_flapping_resets_recovery(self):
        s = policy.LinkState()
        for m in [GOOD] * 4 + [BAD] + [GOOD] * 4:
            self.assertEqual(step(s, "wan2", m, GOOD).action, "keep")

    def test_both_down(self):
        s = policy.LinkState()
        step(s, "wan1", BAD, BAD)
        self.assertEqual(step(s, "wan1", BAD, BAD).action, "no_healthy_path")

    def test_thresholds(self):
        self.assertTrue(policy.Measure(20, 150).healthy(P))
        self.assertFalse(policy.Measure(40, 10).healthy(P))
        self.assertFalse(policy.Measure(0, 200).healthy(P))


class ConfigTest(unittest.TestCase):
    def test_default_config(self):
        cfg = config.load()
        a, b = cfg.sites["s1"], cfg.sites["s2"]
        self.assertEqual(cfg.tunnel("wan1", a, b).remote_ip, cfg.tunnel("wan1", b, a).local_ip)
        self.assertEqual(len(cfg.links()), 3)

    def test_vxlan_names_and_unique_vni(self):
        cfg = config.load()
        tunnels = [cfg.tunnel(w, a, b) for a, b in cfg.links() for w in cfg.wans]
        self.assertEqual(tunnels[0].ifname, "vx1-s2")
        self.assertEqual(len({t.vni for t in tunnels}), 6)

    def test_overlap_rejected(self):
        import yaml
        data = yaml.safe_load(config.DEFAULT_CONFIG.read_text())
        data["sites"]["s2"]["lan"] = "10.1.0.0/24"
        with self.assertRaises(ValueError):
            config.Config(data)


class AgentTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cfg = config.load()
        self.agent = agent.Agent(self.cfg, events=Path(tmp.name) / "e.jsonl",
                                 state_file=Path(tmp.name) / "s.json")

    def test_dry_run_never_changes_routes(self):
        self.agent.dry_run = True
        with mock.patch.object(self.agent, "measure",
                               side_effect=lambda a, b, w: BAD if w == "wan1" else GOOD), \
             mock.patch.object(self.agent, "current_wan", return_value="wan1"), \
             mock.patch.object(net, "replace_route") as replace:
            self.agent.cycle()
            snapshot = self.agent.cycle()
        replace.assert_not_called()
        self.assertIn('sdwan_path_active{link="s1-s2",wan="wan1"} 1', render(snapshot))

    def test_missing_interface_is_refused(self):
        a, b = self.cfg.sites["s1"], self.cfg.sites["s2"]
        with mock.patch.object(net, "namespaces", return_value={"s1r", "s2r"}), \
             mock.patch.object(net, "interface_exists", return_value=False), \
             mock.patch.object(net, "replace_route") as replace:
            self.assertTrue(self.agent.apply(a, b, "wan1", "wan2").startswith("failed"))
        replace.assert_not_called()

    def test_ping_parser(self):
        text = ("5 packets transmitted, 4 received, 20% packet loss, time 8ms\n"
                "rtt min/avg/max/mdev = 1.0/2.5/3.0/0.1 ms\n")
        self.assertEqual(net.parse_ping(text), (20.0, 2.5))


if __name__ == "__main__":
    unittest.main()
