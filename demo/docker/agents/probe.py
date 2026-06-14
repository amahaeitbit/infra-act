#!/usr/bin/env python3
"""
probe (live container) — mirrors self-healing/health-probe.sh. Reads each node's
PFC pause-rate + bandwidth from fabric-sim and writes the RoCEHealthy condition.
"""
import os
import time
import json
import urllib.request

FABRIC = os.getenv("FABRIC_URL", "http://fabric-sim:8080")
INTERVAL = int(os.getenv("PROBE_INTERVAL", "5"))
PFC_MAX = float(os.getenv("PFC_PAUSE_PER_SEC", "1000"))
BW_MIN = float(os.getenv("MIN_BW_GBPS", "50"))


def log(*a):
    print("[probe]", *a, flush=True)


def get_state():
    with urllib.request.urlopen(f"{FABRIC}/state", timeout=8) as r:
        return json.loads(r.read().decode())


def post(path, body):
    req = urllib.request.Request(f"{FABRIC}{path}", data=json.dumps(body).encode(),
                                 method="POST")
    req.add_header("Content-Type", "application/json")
    urllib.request.urlopen(req, timeout=8).read()


def main():
    log(f"starting (fabric={FABRIC} pfc_max={PFC_MAX}/s bw_min={BW_MIN}Gbps)")
    while True:
        try:
            for name, n in get_state()["nodes"].items():
                healthy = n["pfc_pps"] <= PFC_MAX and n["bw_gbps"] >= BW_MIN
                reason = "OK"
                if n["pfc_pps"] > PFC_MAX:
                    reason = f"PFCStorm({n['pfc_pps']}/s)"
                elif n["bw_gbps"] < BW_MIN:
                    reason = f"LowBandwidth({n['bw_gbps']}Gbps)"
                post("/condition", {"node": name, "type": "RoCEHealthy",
                                    "status": "True" if healthy else "False",
                                    "reason": reason})
                if not healthy:
                    log(f"{name}: RoCEHealthy=False {reason}")
        except Exception as e:  # noqa: BLE001
            log("error:", e)
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
