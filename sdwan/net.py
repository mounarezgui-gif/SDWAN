"""Exécution contrôlée des commandes réseau (jamais de shell=True)."""
import re
import subprocess


class CommandError(RuntimeError):
    pass


def run(args, check=True, timeout=30):
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise CommandError(f"{' '.join(args)} : {exc}") from exc
    if check and result.returncode != 0:
        raise CommandError(f"{' '.join(args)} : {result.stderr.strip()}")
    return result


def in_ns(namespace, *args, **kwargs):
    return run(["ip", "netns", "exec", namespace, *args], **kwargs)


def namespaces():
    return {line.split()[0] for line in run(["ip", "netns", "list"]).stdout.splitlines() if line}


def interface_exists(namespace, ifname):
    return run(["ip", "-n", namespace, "link", "show", "dev", ifname], check=False).returncode == 0


def route_device(namespace, prefix):
    out = run(["ip", "-n", namespace, "route", "show", prefix], check=False).stdout
    match = re.search(r"\bdev (\S+)", out)
    return match.group(1) if match else None


def replace_route(namespace, prefix, via, dev):
    run(["ip", "-n", namespace, "route", "replace", prefix, "via", via, "dev", dev])


def parse_ping(output):
    """Retourne (perte %, RTT moyen ms ou None)."""
    loss = re.search(r"([\d.]+)% packet loss", output)
    rtt = re.search(r"= [\d.]+/([\d.]+)/", output)
    return (float(loss.group(1)) if loss else 100.0,
            float(rtt.group(1)) if rtt else None)


def ping(namespace, target, source, count, interval, timeout):
    args = ["ping", "-n", "-q", "-c", str(count), "-i", str(interval),
            "-W", str(timeout), "-I", source, target]
    try:
        result = in_ns(namespace, *args, check=False, timeout=count * (interval + timeout) + 5)
    except CommandError:
        return 100.0, None
    return parse_ping(result.stdout)
