#!/usr/bin/env python3
"""
infra-act path-monitor demo (no cluster, no real fabric)
========================================================
Simulates a BGP EVPN leaf-spine fabric and shows the path monitor detecting:
  - BGP/BFD session state on the node uplinks
  - ECMP next-hop count to remote GPUs
  - per-path loss / latency
...then a path silently degrades, the monitor flags PathHealthy=False, and the
remediation + Photon alert loop kicks in. Mirrors path-monitor/path-monitor.py.

Run:  python3 demo/path-monitor-demo.py
"""
import time
import random

B, G, Y, R, C, Z = "\033[34m", "\033[32m", "\033[33m", "\033[31m", "\033[36m", "\033[0m"
def title(s): print(f"\n{C}{'='*70}{Z}\n{C}{s}{Z}\n{C}{'='*70}{Z}")
def info(s):  print(f"{B}==>{Z} {s}")
def ok(s):    print(f"{G}[ok]{Z} {s}")
def warn(s):  print(f"{Y}[!]{Z} {s}")
def bad(s):   print(f"{R}[x]{Z} {s}")

MIN_ECMP = 2
MAX_LOSS = 2.0     # %
MAX_RTT = 5.0      # ms

# Simulated fabric: node has 2 uplinks (to spine-1, spine-2), each a BGP/BFD peer.
fabric = {
    "uplinks": [
        {"iface": "ens1f0", "peer": "spine-1", "bgp": "Established", "bfd": "up"},
        {"iface": "ens1f1", "peer": "spine-2", "bgp": "Established", "bfd": "up"},
    ],
    # remote GPU prefix reachable via both spines (ECMP)
    "remote": "192.168.50.0/24",
    "paths": [
        {"via": "10.0.0.1", "spine": "spine-1", "loss": 0.0, "rtt": 1.8},
        {"via": "10.0.0.2", "spine": "spine-2", "loss": 0.0, "rtt": 1.9},
    ],
}


def show_bgp():
    print("  BGP / BFD sessions (show bgp summary):")
    all_up = True
    for u in fabric["uplinks"]:
        up = u["bgp"] == "Established" and u["bfd"] == "up"
        all_up = all_up and up
        c = G if up else R
        print(f"    {c}{u['iface']:8} → {u['peer']:8} bgp={u['bgp']:12} bfd={u['bfd']}{Z}")
    return all_up


def show_paths():
    print(f"  ECMP paths to {fabric['remote']} (ip route get):")
    good = 0
    for p in fabric["paths"]:
        healthy = p["loss"] <= MAX_LOSS and p["rtt"] <= MAX_RTT
        good += 1 if healthy else 0
        c = G if healthy else R
        flag = "" if healthy else "  ← DEGRADED"
        print(f"    {c}via {p['via']:10} ({p['spine']}) "
              f"loss={p['loss']:4.1f}%  rtt={p['rtt']:4.1f}ms{flag}{Z}")
    return good


def photon(title_text, message, severity):
    color = {"info": G, "warning": Y, "critical": R}.get(severity, B)
    icon = {"info": "🔔", "warning": "⚠️ ", "critical": "🚨"}.get(severity, "🔔")
    print(f"\n  {color}┌── PHOTON PUSH → admin ───────────────────────────{Z}")
    print(f"  {color}│ {icon} [infra-act] {title_text}{Z}")
    print(f"  {color}│    {message}{Z}")
    print(f"  {color}└──────────────────────────────────────────────────{Z}")


def sweep(label):
    print(f"\n{B}=== path-monitor sweep ({label}) ==={Z}")
    bgp_ok = show_bgp()
    good = show_paths()
    print()
    if bgp_ok:
        ok(f"BGPHealthy=True (all uplink sessions Established/Up)")
    else:
        bad("BGPHealthy=False (uplink session down)")
    if good >= MIN_ECMP:
        ok(f"PathHealthy=True ({good}/{len(fabric['paths'])} ECMP paths healthy)")
    else:
        bad(f"PathHealthy=False (only {good}/{MIN_ECMP} healthy ECMP paths)")
    return bgp_ok, good


def main():
    title("infra-act PATH MONITOR — BGP EVPN fabric + ECMP path health")
    info("node 'gpu-node-03' dual-homed to spine-1 / spine-2 (eBGP + EVPN + BFD)")

    # 1) healthy baseline
    sweep("t+0s healthy")
    time.sleep(1.0)

    # 2) a path silently degrades (grey failure on spine-2 — link up, packets lost)
    warn("t+8s  GREY FAILURE: spine-2 path starts dropping (link still 'up')")
    fabric["paths"][1]["loss"] = 37.0
    fabric["paths"][1]["rtt"] = 14.6
    bgp_ok, good = sweep("t+8s degraded")
    if good < MIN_ECMP:
        photon("ECMP path degraded: gpu-node-03",
               "PathHealthy=PathDegraded — via 10.0.0.2 (spine-2) loss=37% rtt=14.6ms. "
               "Below minEcmpPaths=2.", "critical")
        info("→ remediation controller will cordon/drain if it persists past cooldown")
    time.sleep(1.2)

    # 3) BFD finally tears the bad session down; ECMP reconverges to 1 good path
    warn("t+15s BFD detects the dead path → BGP withdraws spine-2 route")
    fabric["uplinks"][1]["bgp"] = "Active"
    fabric["uplinks"][1]["bfd"] = "down"
    sweep("t+15s reconverged")
    photon("BGP session down: gpu-node-03",
           "BGPHealthy=SessionDown — ens1f1→spine-2 (bfd down). Traffic on spine-1 only.",
           "warning")
    time.sleep(1.2)

    # 4) operator/fabric repairs spine-2; everything recovers
    ok("t+40s spine-2 link repaired; BGP/BFD re-establish, ECMP restored")
    fabric["uplinks"][1].update(bgp="Established", bfd="up")
    fabric["paths"][1].update(loss=0.0, rtt=1.9)
    sweep("t+40s recovered")
    photon("Fabric recovered: gpu-node-03",
           "BGPHealthy + PathHealthy back to True — 2/2 ECMP paths healthy.", "info")

    title("Demo complete ✔")
    print("In-cluster this runs as the infra-act-path-monitor DaemonSet, writing")
    print("BGPHealthy / PathHealthy node conditions consumed by remediation + alerts.")


if __name__ == "__main__":
    main()
