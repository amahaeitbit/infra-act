#!/usr/bin/env python3
"""
alert-agent (live container) — mirrors self-healing/alert-agent.py. Watches node
conditions in fabric-sim and pushes Photon notifications (to photon-mock) when a
condition flips to False, plus an "info" recovery notice when it clears.
"""
import os
import time
import json
import urllib.request

FABRIC = os.getenv("FABRIC_URL", "http://fabric-sim:8080")
PHOTON = os.getenv("PHOTON_URL", "http://photon-mock:9099/api/push")
CLUSTER = os.getenv("CLUSTER_NAME", "infra-act")
INTERVAL = int(os.getenv("POLL_SECONDS", "4"))
DEDUP = int(os.getenv("DEDUP_SECONDS", "30"))
WATCHED = ("RoCEHealthy", "RDMADeviceHealthy", "GPUHealthy", "BGPHealthy", "PathHealthy")
CRIT = ("RoCEHealthy", "RDMADeviceHealthy")

_sent = {}
_node_healthy = {}


def log(*a):
    print("[alert-agent]", *a, flush=True)


def get_state():
    with urllib.request.urlopen(f"{FABRIC}/state", timeout=8) as r:
        return json.loads(r.read().decode())


def photon(title, message, severity):
    payload = {"title": f"[{CLUSTER}] {title}", "message": message,
               "severity": severity, "timestamp": int(time.time())}
    try:
        req = urllib.request.Request(PHOTON, data=json.dumps(payload).encode(),
                                     method="POST")
        req.add_header("Content-Type", "application/json")
        urllib.request.urlopen(req, timeout=8).read()
        log(f"photon -> [{severity}] {title}")
    except Exception as e:  # noqa: BLE001
        log("photon send error:", e)


def notify(key, title, message, severity):
    now = time.time()
    if now - _sent.get(key, 0) < DEDUP:
        return
    _sent[key] = now
    photon(title, message, severity)


def main():
    log(f"starting (fabric={FABRIC} photon={PHOTON})")
    photon("alert agent online",
           f"infra-act alert agent started — watching {', '.join(WATCHED)}.", "info")
    while True:
        try:
            for name, n in get_state()["nodes"].items():
                problem = None
                for ct in WATCHED:
                    c = n["conditions"].get(ct)
                    if c and c["status"] == "False":
                        sev = "critical" if ct in CRIT else "warning"
                        problem = (sev, f"{ct}={c['reason']}")
                        break
                if problem:
                    sev, reason = problem
                    notify(f"{name}:{reason}",
                           f"Node unhealthy: {name}",
                           f"{reason}. Self-healing is remediating.", sev)
                    _node_healthy[name] = False
                else:
                    if _node_healthy.get(name) is False:
                        notify(f"{name}:resolved:{int(time.time()//DEDUP)}",
                               f"Node recovered: {name}",
                               "All conditions healthy again — back in service.", "info")
                    _node_healthy[name] = True
        except Exception as e:  # noqa: BLE001
            log("error:", e)
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
