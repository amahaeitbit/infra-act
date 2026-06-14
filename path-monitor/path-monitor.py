#!/usr/bin/env python3
"""
infra-act path monitor
======================
Monitors the BGP EVPN fabric *from the GPU node's perspective* and writes node
conditions that the remediation controller + alert agent react to.

It checks three things that a plain "node Ready" never catches:
  1. BGP / BFD session state on the node's uplinks (via FRR `vtysh`)
  2. ECMP next-hop count to each remote GPU prefix (`ip route get`)
  3. Per-path health — loss / latency / jitter probed independently per next-hop

Conditions written (Kubernetes node /status):
  BGPHealthy      = all uplink BGP/BFD sessions Established/Up
  PathHealthy     = every remote has >=minEcmpPaths good ECMP paths

Dependency-light: talks to the Kubernetes API over urllib; shells out to
`vtysh`, `ip`, and `ping` which exist on the FRR/host-net image.

Env:
  NODE_NAME            node to patch (downward API)
  PROBE_INTERVAL       seconds between sweeps (default 30)
  MIN_ECMP_PATHS       minimum healthy ECMP paths per remote (default 2)
  MAX_PATH_LOSS_PCT    per-path loss % that marks a path bad (default 2)
  MAX_PATH_RTT_MS      per-path RTT ceiling in ms (default 5)
  REMOTE_PREFIXES      comma list of remote GPU IPs/CIDRs to probe
"""
import os
import re
import json
import ssl
import time
import subprocess
import urllib.request

NODE_NAME = os.getenv("NODE_NAME", "unknown")
PROBE_INTERVAL = int(os.getenv("PROBE_INTERVAL", "30"))
MIN_ECMP_PATHS = int(os.getenv("MIN_ECMP_PATHS", "2"))
MAX_PATH_LOSS = float(os.getenv("MAX_PATH_LOSS_PCT", "2"))
MAX_PATH_RTT = float(os.getenv("MAX_PATH_RTT_MS", "5"))
REMOTES = [p for p in os.getenv("REMOTE_PREFIXES", "").split(",") if p.strip()]

API = "https://kubernetes.default.svc"
SA = "/var/run/secrets/kubernetes.io/serviceaccount"
CTX = ssl.create_default_context(cafile=f"{SA}/ca.crt") if os.path.exists(f"{SA}/ca.crt") else None
_TOKEN = None


def log(*a):
    print("[path-monitor]", *a, flush=True)


def sh(cmd):
    try:
        return subprocess.run(cmd, shell=True, capture_output=True, text=True,
                              timeout=12).stdout
    except Exception as e:  # noqa: BLE001
        log(f"cmd error '{cmd}': {e}")
        return ""


# ---------------------------------------------------------------------------
# Kubernetes
# ---------------------------------------------------------------------------
def token():
    global _TOKEN
    if _TOKEN is None and os.path.exists(f"{SA}/token"):
        with open(f"{SA}/token") as f:
            _TOKEN = f.read().strip()
    return _TOKEN or ""


def set_condition(ctype, status, reason, msg):
    if not os.path.exists(f"{SA}/token"):
        log(f"(no SA) would set {ctype}={status} ({reason}: {msg})")
        return
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    body = {"status": {"conditions": [{
        "type": ctype, "status": status, "reason": reason, "message": msg,
        "lastHeartbeatTime": now, "lastTransitionTime": now}]}}
    req = urllib.request.Request(
        f"{API}/api/v1/nodes/{NODE_NAME}/status",
        data=json.dumps(body).encode(), method="PATCH")
    req.add_header("Authorization", f"Bearer {token()}")
    req.add_header("Content-Type", "application/strategic-merge-patch+json")
    try:
        urllib.request.urlopen(req, context=CTX, timeout=12).read()
    except Exception as e:  # noqa: BLE001
        log(f"patch {ctype} failed: {e}")


# ---------------------------------------------------------------------------
# BGP / BFD
# ---------------------------------------------------------------------------
def bgp_state():
    """Return (ok, summary). Parses 'show bgp summary' + 'show bfd peers brief'."""
    out = sh("vtysh -c 'show bgp summary' 2>/dev/null")
    if not out:
        return None, "FRR/vtysh unavailable"
    # Count established sessions: state/up column shows a number (uptime) when up.
    established = len(re.findall(r"\b(Established|\d+:\d+:\d+|\d+d\d+h)\b", out))
    # 'Idle'/'Active'/'Connect' indicate a down peer
    down = len(re.findall(r"\b(Idle|Active|Connect|OpenSent|OpenConfirm)\b", out))
    bfd = sh("vtysh -c 'show bfd peers brief' 2>/dev/null")
    bfd_down = len(re.findall(r"\bdown\b", bfd, re.IGNORECASE))
    ok = down == 0 and bfd_down == 0 and established > 0
    return ok, f"bgp_up={established} bgp_down={down} bfd_down={bfd_down}"


# ---------------------------------------------------------------------------
# ECMP + per-path probing
# ---------------------------------------------------------------------------
def ecmp_nexthops(prefix):
    """Return list of next-hop IPs for a remote prefix."""
    out = sh(f"ip route get {prefix.split('/')[0]} 2>/dev/null")
    nhs = re.findall(r"via (\d+\.\d+\.\d+\.\d+)", out)
    if not nhs:  # multipath form
        out2 = sh(f"ip route show {prefix} 2>/dev/null")
        nhs = re.findall(r"via (\d+\.\d+\.\d+\.\d+)", out2)
    return list(dict.fromkeys(nhs))


def probe_path(nexthop):
    """Ping a next-hop; return (loss_pct, avg_rtt_ms)."""
    out = sh(f"ping -c 5 -i 0.2 -W 1 {nexthop} 2>/dev/null")
    loss_m = re.search(r"(\d+(?:\.\d+)?)% packet loss", out)
    rtt_m = re.search(r"=\s*[\d.]+/([\d.]+)/", out)  # min/avg/max
    loss = float(loss_m.group(1)) if loss_m else 100.0
    rtt = float(rtt_m.group(1)) if rtt_m else 999.0
    return loss, rtt


def path_state():
    if not REMOTES:
        return None, "no REMOTE_PREFIXES configured"
    bad = []
    total_good = 0
    for prefix in REMOTES:
        nhs = ecmp_nexthops(prefix)
        good = 0
        for nh in nhs:
            loss, rtt = probe_path(nh)
            if loss <= MAX_PATH_LOSS and rtt <= MAX_PATH_RTT:
                good += 1
            else:
                bad.append(f"{prefix} via {nh} (loss={loss:.0f}% rtt={rtt:.1f}ms)")
        total_good += good
        if good < MIN_ECMP_PATHS:
            bad.append(f"{prefix}: only {good}/{MIN_ECMP_PATHS} healthy ECMP paths")
    ok = len(bad) == 0
    summary = "all paths healthy" if ok else "; ".join(bad[:4])
    return ok, summary


# ---------------------------------------------------------------------------
# Main loop
# ---------------------------------------------------------------------------
def sweep():
    bok, bsum = bgp_state()
    if bok is None:
        log(f"BGP: {bsum}")
    else:
        set_condition("BGPHealthy", "True" if bok else "False",
                      "OK" if bok else "SessionDown", bsum)
        log(f"BGPHealthy={'True' if bok else 'False'} ({bsum})")

    pok, psum = path_state()
    if pok is None:
        log(f"PATH: {psum}")
    else:
        set_condition("PathHealthy", "True" if pok else "False",
                      "OK" if pok else "PathDegraded", psum)
        log(f"PathHealthy={'True' if pok else 'False'} ({psum})")


def main():
    log(f"starting on {NODE_NAME} (interval={PROBE_INTERVAL}s "
        f"min_ecmp={MIN_ECMP_PATHS} remotes={REMOTES or 'none'})")
    while True:
        try:
            sweep()
        except Exception as e:  # noqa: BLE001
            log("sweep error:", e)
        time.sleep(PROBE_INTERVAL)


if __name__ == "__main__":
    main()
