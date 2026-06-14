#!/usr/bin/env python3
"""
path-monitor (live container) — mirrors path-monitor/path-monitor.py but talks
to fabric-sim instead of the real FRR/kernel. Polls every node, evaluates
BGP/BFD + per-path ECMP health, and writes BGPHealthy / PathHealthy conditions
back to fabric-sim.
"""
import os
import time
import json
import urllib.request

FABRIC = os.getenv("FABRIC_URL", "http://fabric-sim:8080")
INTERVAL = int(os.getenv("PROBE_INTERVAL", "5"))
MIN_ECMP = int(os.getenv("MIN_ECMP_PATHS", "2"))
MAX_LOSS = float(os.getenv("MAX_PATH_LOSS_PCT", "2"))
MAX_RTT = float(os.getenv("MAX_PATH_RTT_MS", "5"))


def log(*a):
    print("[path-monitor]", *a, flush=True)


def get_state():
    with urllib.request.urlopen(f"{FABRIC}/state", timeout=8) as r:
        return json.loads(r.read().decode())


def post(path, body):
    data = json.dumps(body).encode()
    req = urllib.request.Request(f"{FABRIC}{path}", data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    urllib.request.urlopen(req, timeout=8).read()


def eval_node(n):
    # BGP / BFD
    up = [u for u in n["uplinks"] if u["bgp"] == "Established" and u["bfd"] == "up"]
    bgp_ok = len(up) == len(n["uplinks"])
    bgp_reason = "OK" if bgp_ok else "SessionDown(" + \
        ",".join(u["iface"] for u in n["uplinks"]
                 if not (u["bgp"] == "Established" and u["bfd"] == "up")) + ")"
    # ECMP path health
    good = sum(1 for p in n["paths"] if p["loss"] <= MAX_LOSS and p["rtt"] <= MAX_RTT)
    path_ok = good >= MIN_ECMP
    path_reason = "OK" if path_ok else f"PathDegraded({good}/{MIN_ECMP})"
    return (bgp_ok, bgp_reason), (path_ok, path_reason)


def main():
    log(f"starting (fabric={FABRIC} interval={INTERVAL}s min_ecmp={MIN_ECMP})")
    while True:
        try:
            st = get_state()
            for name, n in st["nodes"].items():
                (bgp_ok, br), (path_ok, pr) = eval_node(n)
                post("/condition", {"node": name, "type": "BGPHealthy",
                                    "status": "True" if bgp_ok else "False", "reason": br})
                post("/condition", {"node": name, "type": "PathHealthy",
                                    "status": "True" if path_ok else "False", "reason": pr})
                if not (bgp_ok and path_ok):
                    log(f"{name}: BGP={br} PATH={pr}")
        except Exception as e:  # noqa: BLE001
            log("error:", e)
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
