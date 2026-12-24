"""Agent SD-WAN à score : note chaque route, anticipe et choisit la meilleure.

Lancement :  sudo python3 agent_intelligent.py   (--dry-run pour un essai)
"""
from collections import defaultdict, deque
from statistics import pstdev

from sdwan import agent

MARGE = 20        # points d'avance exigés pour changer (évite le va-et-vient)
CONFIRMATION = 2  # mesures de suite avant de changer


class AgentIntelligent(agent.Agent):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.latences = defaultdict(lambda: deque(maxlen=5))
        self.avantage = defaultdict(int)  # mesures où l'autre route est bien meilleure
        self.stable = defaultdict(int)    # mesures saines de la route principale

    def noter(self, chemin, m):
        """Note sur 100 : latence (avec tendance), pertes et instabilité."""
        hist = self.latences[chemin]
        if m.latency_ms is None or m.loss_pct >= 100:
            hist.clear()
            return 0, "coupée"
        hist.append(m.latency_ms)
        pente = max(0, (hist[-1] - hist[0]) / (len(hist) - 1)) if len(hist) > 2 else 0
        prevue = m.latency_ms + pente
        gigue = pstdev(hist) if len(hist) > 1 else 0
        cfg = self.cfg.agent
        note = (100 - 50 * prevue / cfg["max_latency_ms"]
                - 50 * m.loss_pct / cfg["max_loss_pct"] - min(15, gigue / 4))
        detail = (f"{m.latency_ms:.0f} ms, prévu {prevue:.0f} ms, "
                  f"perte {m.loss_pct:.0f} %, gigue {gigue:.0f} ms")
        return max(0, round(note)), detail

    def handle_link(self, a, b, measures):
        cle = self.key(a, b)
        actif = self.current_wan(a, b)
        if actif is None:
            return super().handle_link(a, b, measures)

        notes = {w: self.noter((cle, w), m) for w, m in measures.items()}
        sain = {w: m.healthy(self.cfg.agent) for w, m in measures.items()}
        principal, autre = self.cfg.primary, self.cfg.other_wan(actif)
        self.stable[cle] = self.stable[cle] + 1 if sain[principal] else 0

        mieux = sain[autre] and notes[autre][0] - notes[actif][0] >= MARGE
        self.avantage[cle] = self.avantage[cle] + 1 if mieux else 0

        cible, raison = None, ""
        if sain[autre] and notes[actif][0] == 0 and measures[actif].loss_pct >= 100:
            cible, raison = autre, "route coupée, changement immédiat"
        elif self.avantage[cle] >= CONFIRMATION:
            cible, raison = autre, "route nettement meilleure"
        elif (actif != principal
              and self.stable[cle] >= self.cfg.agent["primary_recovery_cycles"]
              and notes[principal][0] >= notes[actif][0] - 5):
            cible, raison = principal, "route principale redevenue stable"

        detail = " | ".join(f"{w} {n}/100 ({d})" for w, (n, d) in notes.items())
        if cible is None:
            if not sain[actif]:
                self.log("surveillance", link=cle, active=actif, scores=detail)
            return actif

        resultat = "dry-run" if self.dry_run else self.apply(a, b, actif, cible)
        self.log("failback" if cible == principal else "failover", link=cle,
                 target=cible, reason=raison, scores=detail, result=resultat)
        if resultat == "success":
            self.switches[cle] += 1
            self.avantage[cle] = 0
            return cible
        return actif


if __name__ == "__main__":
    agent.Agent = AgentIntelligent  # réutilise la boucle de l'agent d'origine
    agent.main()
