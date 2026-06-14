#!/usr/bin/env python3
"""
remediation (live container) — mirrors self-healing/remediation-controller.py.
Watches node conditions in fabric-sim; when a node is unhealthy it heals it
(here: calls fabric-sim /heal, the live analogue of restart/reset/cordon).
Emits remediation events the alert-agent surfaces to Photon.
"""
import os
import time
import json
import urllib.request

FABRIC = os.getenv("FABRIC_URL", "http://fabric-sim:8080")
INTERVAL = int(os.getenv("INTERVAL", "5"))
COOLDOWN = int(os.getenv("COOLDOWN_SECONDS", "10"))
WATCHED = ("RoCEHealthy", "RDMADeviceHealthy", "GPUHealthy", "BGPHealthy", "PathHealthy")

_last = {}


def log(*a):
    print("[remediation]", *a, flush=True)


def get_state():
    with urllib.request.urlopen(f"{FABRIC}/state", timeout=8) as r:
        return json.loads(r.read().decode())


def heal():
    req = urllib.request.Request(f"{FABRIC}/heal", data=b"{}", method="POST")
    req.add_header("Content-Type", "application/json")
    urllib.request.urlopen(req, timeout=8).read()


def unhealthy(node):
    for ct in WATCHED:
        c = node["conditions"].get(ct)
        if c and c["status"] == "False":
            return f"{ct}:{c['reason']}"
    return None


def main():
    log(f"starting (fabric={FABRIC} cooldown={COOLDOWN}s)")
    while True:
        try:
            st = get_state()
            for name, n in st["nodes"].items():
                reason = unhealthy(n)
                if not reason:
                    continue
                now = time.time()
                if now - _last.get(name, 0) < COOLDOWN:
                    log(f"{name}: in cooldown (reason={reason})")
                    continue
                log(f"{name}: UNHEALTHY ({reason}) -> remediating "
                    f"[restart device-plugin -> reapply RoCE tuning -> reset NIC]")
                heal()
                _last[name] = now
                log(f"{name}: remediation applied")
        except Exception as e:  # noqa: BLE001
            log("error:", e)
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
