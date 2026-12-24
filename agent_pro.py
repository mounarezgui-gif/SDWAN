"""Agent IA SD-WAN complet : surveille seul, obéit aux ordres et explique.

Nécessite agent_intelligent.py.   Lancement :  sudo python3 agent_pro.py
Instantané : « état », « problème ».
Ordres : « passe s1-s2 sur wan2 », « auto s1-s2 », « quitter ».
Toute autre phrase est une question posée à l'IA.
"""
import json
import os
import re
import sys
import threading
import urllib.request
from collections import deque

from agent_intelligent import AgentIntelligent
from sdwan.config import load

URL = os.environ.get("OLLAMA_URL", "http://localhost:11434/api/chat")
MODEL = os.environ.get("OLLAMA_MODEL", "qwen-sdwan-fr")

CONSIGNE = """Tu es l'agent IA d'un SD-WAN de 3 sites (s1, s2, s3) en maillage complet.
Chaque liaison a deux routes VXLAN : wan1 (principale) et wan2 (secours).
Ryu commute les bridges ; c'est toi, et non Ryu, qui choisis la route WAN.
Ton moteur note chaque route sur 100 (latence, tendance, pertes, gigue).
Réponds en français simple, en 4 phrases au maximum, à partir des données.
Si toutes les routes sont coupées, dis que c'est une panne et qu'aucune n'est meilleure.
Si tu ne sais pas, dis-le."""


class AgentPro(AgentIntelligent):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.manuel = set()  # liaisons dont la route a été imposée
        self.verrou = threading.Lock()
        self.memoire = deque(maxlen=6)  # trois derniers échanges

    def handle_link(self, a, b, measures):
        cle = self.key(a, b)
        if cle in self.manuel:
            actif = self.current_wan(a, b)
            if actif and measures[actif].healthy(self.cfg.agent):
                return actif
            self.manuel.discard(cle)  # la sécurité passe avant l'ordre
            self.log("retour_automatique", link=cle, reason="route imposée dégradée")
        return super().handle_link(a, b, measures)

    def ordonner(self, cle, wan):
        paires = {self.key(a, b): (a, b) for a, b in self.cfg.links()}
        if cle not in paires or wan not in self.cfg.wans:
            return "Liaisons : s1-s2, s1-s3, s2-s3. Routes : wan1, wan2."
        a, b = paires[cle]
        if input(f"Passer {cle} sur {wan} ? (oui/non) ").strip().lower() != "oui":
            return "Annulé."
        with self.verrou:
            actuel = self.current_wan(a, b)
            if actuel is None:
                return "Routes incohérentes : relancez le déploiement."
            if not self.measure(a, b, wan).healthy(self.cfg.agent):
                return f"Refusé : {wan} est en mauvais état."
            resultat = "success" if actuel == wan else self.apply(a, b, actuel, wan)
            if resultat == "success":
                self.manuel.add(cle)
            self.log("ordre_utilisateur", link=cle, target=wan, result=resultat)
        return f"Résultat : {resultat}. Tapez « auto {cle} » pour me rendre la main."

    def resume(self):
        """Une ligne courte par liaison, à partir des dernières mesures."""
        etat = json.loads(self.state_file.read_text(encoding="utf-8"))
        lignes = []
        for cle, d in etat["links"].items():
            routes = ", ".join(
                f"{w} {'saine' if m['healthy'] else 'MAUVAISE'} "
                f"({m['latency_ms']} ms, perte {m['loss_pct']:.0f} %)"
                for w, m in d["paths"].items())
            lignes.append(f"{cle} utilise {d['active']} : {routes}")
        return "\n".join(lignes)

    def demander(self, question):
        try:
            etat = self.resume()
            journal = self.events.read_text(encoding="utf-8").splitlines()[-3:]
        except OSError:
            return "Pas encore de mesures, réessayez dans 10 secondes."
        donnees = f"Mesures : {etat}\nJournal : {journal}\nQuestion : {question}"
        corps = {"model": MODEL, "stream": True, "keep_alive": "60m",
                 "options": {"temperature": 0, "num_predict": 150},
                 "messages": [{"role": "system", "content": CONSIGNE}, *self.memoire,
                              {"role": "user", "content": donnees}]}
        requete = urllib.request.Request(URL, json.dumps(corps).encode(),
                                         {"Content-Type": "application/json"})
        with urllib.request.urlopen(requete, timeout=600) as reponse:
            morceaux = []
            print("IA : ", end="", flush=True)
            for ligne in reponse:  # affichage au fur et à mesure
                morceau = json.loads(ligne).get("message", {}).get("content", "")
                print(morceau, end="", flush=True)
                morceaux.append(morceau)
            print()
            texte = "".join(morceaux).strip()
        self.memoire.extend([{"role": "user", "content": question},
                             {"role": "assistant", "content": texte}])
        return ""

    def traiter(self, phrase):
        p = phrase.lower()
        ordre = re.match(r"(?:passe|bascule|mets)\b.*?(s\d-s\d).*?(wan\d)", p)
        if ordre:  # les ordres sont lus sans l'IA : immédiat et sans erreur
            return self.ordonner(*ordre.groups())
        auto = re.match(r"auto\s+(s\d-s\d)", p)
        if auto:
            self.manuel.discard(auto.group(1))
            return f"Je reprends le contrôle de {auto.group(1)}."
        if re.fullmatch(r"(etat|état|statut|routes?|probl[eè]me)\s*\??", p):
            try:  # réponse immédiate, sans l'IA
                return "\n" + self.resume()
            except OSError:
                return "Pas encore de mesures, réessayez dans 10 secondes."
        return self.demander(phrase)

    def surveiller(self, arret):
        while not arret.is_set():
            try:
                with self.verrou:
                    self.cycle()
            except Exception as exc:  # la surveillance ne doit pas s'arrêter
                self.log("error", error=repr(exc))
            arret.wait(self.cfg.agent["interval_seconds"])


def main():
    if os.geteuid() != 0:
        sys.exit("Droits root requis (sudo).")
    agent, arret = AgentPro(load()), threading.Event()
    threading.Thread(target=agent.surveiller, args=(arret,), daemon=True).start()
    print(f"Agent IA actif ({MODEL}) : je surveille le réseau, vous pouvez me parler.")
    while True:
        try:
            phrase = input("\nVous : ").strip()
            if phrase.lower() == "quitter":
                break
            if phrase:
                reponse = agent.traiter(phrase)
                if reponse:
                    print("Agent :", reponse)
        except (EOFError, KeyboardInterrupt):
            break
        except Exception as exc:
            print(f"Erreur : {exc}")
    arret.set()


if __name__ == "__main__":
    main()
