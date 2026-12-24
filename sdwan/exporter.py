"""Exporter Prometheus (bibliothèque standard) basé sur l'état écrit par l'agent."""
import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .agent import STATE


def render(state):
    lines = ["sdwan_agent_last_cycle_timestamp_seconds %f" % state["timestamp"]]
    for link, data in state["links"].items():
        lines.append(f'sdwan_path_switches_total{{link="{link}"}} {data["switches"]}')
        for wan, path in data["paths"].items():
            labels = f'{{link="{link}",wan="{wan}"}}'
            latency = path["latency_ms"]
            lines.append(f"sdwan_path_loss_percent{labels} {path['loss_pct']}")
            lines.append(f"sdwan_path_latency_ms{labels} {'NaN' if latency is None else latency}")
            lines.append(f"sdwan_path_healthy{labels} {int(path['healthy'])}")
            lines.append(f"sdwan_path_active{labels} {int(data['active'] == wan)}")
    return "\n".join(lines) + "\n"


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/metrics":
            self.send_error(404)
            return
        try:
            body = render(json.loads(STATE.read_text(encoding="utf-8")))
        except (OSError, ValueError, KeyError):
            self.send_error(503, "Etat de l'agent indisponible")
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *args):
        pass


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=9101)
    parser.add_argument("--bind", default="0.0.0.0")
    args = parser.parse_args()
    print(f"Exporter sur http://{args.bind}:{args.port}/metrics", flush=True)
    ThreadingHTTPServer((args.bind, args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
