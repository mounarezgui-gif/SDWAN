"""Politique de décision déterministe avec hystérésis (sans effet de bord)."""
from dataclasses import dataclass


@dataclass
class Measure:
    loss_pct: float
    latency_ms: float = None
    present: bool = True

    def healthy(self, params):
        return (self.present and self.latency_ms is not None
                and self.loss_pct <= params["max_loss_pct"]
                and self.latency_ms <= params["max_latency_ms"])


@dataclass
class LinkState:
    bad_cycles: int = 0        # cycles dégradés consécutifs du chemin actif
    recovery_cycles: int = 0   # cycles sains consécutifs du principal


@dataclass
class Decision:
    action: str      # keep | failover | failback | no_healthy_path
    target: str
    reason: str


def decide(state, active, primary, alternative, measures, params):
    active_ok = measures[active].healthy(params)
    alt_ok = measures[alternative].healthy(params)
    state.bad_cycles = 0 if active_ok else state.bad_cycles + 1

    if active != primary and measures[primary].healthy(params):
        state.recovery_cycles += 1
    else:
        state.recovery_cycles = 0

    if not active_ok:
        needed = params["consecutive_bad_cycles"]
        if state.bad_cycles < needed:
            return Decision("keep", active, f"dégradation {state.bad_cycles}/{needed}")
        if alt_ok:
            return Decision("failover", alternative, f"{active} dégradé, {alternative} sain")
        return Decision("no_healthy_path", active, "aucun chemin sain")

    if active != primary and state.recovery_cycles >= params["primary_recovery_cycles"]:
        return Decision("failback", primary, f"{primary} stable")

    return Decision("keep", active, "chemin actif sain")
