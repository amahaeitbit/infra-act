#!/usr/bin/env python3
"""
infra-act alert-agent demo (no cluster, no real Photon endpoint)
================================================================
Shows the alert agent reacting to a self-healing scenario and pushing Photon
notifications to the administrator. The Photon client here PRINTS the push it
would send (and, if PHOTON_URL/PHOTON_TOKEN are set in the environment, will
actually POST to your Photon endpoint).

Run:
  python3 demo/alert-agent-demo.py
  PHOTON_URL=https://photon.example.com/api/push PHOTON_TOKEN=xxx \
    PHOTON_USER=admin python3 demo/alert-agent-demo.py   # real push
"""
import os
import time
import json
import urllib.request
import urllib.error

B, G, Y, R, C, Z = "\033[34m", "\033[32m", "\033[33m", "\033[31m", "\033[36m", "\033[0m"
def title(s): print(f"\n{C}{'='*68}{Z}\n{C}{s}{Z}\n{C}{'='*68}{Z}")

PHOTON_URL = os.getenv("PHOTON_URL", "").strip()
PHOTON_TOKEN = os.getenv("PHOTON_TOKEN", "").strip()
PHOTON_USER = os.getenv("PHOTON_USER", "admin")
ADMIN = os.getenv("ADMIN_NAME", "admin")
CLUSTER = os.getenv("CLUSTER_NAME", "infra-act")


def photon_push(title_text, message, severity):
    color = {"info": G, "warning": Y, "critical": R}.get(severity, B)
    icon = {"info": "🔔", "warning": "⚠️ ", "critical": "🚨"}.get(severity, "🔔")
    payload = {
        "token": PHOTON_TOKEN, "user": PHOTON_USER,
        "title": f"[{CLUSTER}] {title_text}", "message": message,
        "severity": severity, "timestamp": int(time.time()),
    }
    # Pretty "phone notification" card
    print(f"\n  {color}┌── PHOTON PUSH → {ADMIN} ──────────────────────────{Z}")
    print(f"  {color}│ {icon} [{CLUSTER}] {title_text}{Z}")
    print(f"  {color}│    {message}{Z}")
    print(f"  {color}│    severity={severity}  ·  {time.strftime('%H:%M:%S')}{Z}")
    print(f"  {color}└──────────────────────────────────────────────────{Z}")

    if PHOTON_URL and PHOTON_TOKEN:
        try:
            req = urllib.request.Request(
                PHOTON_URL, data=json.dumps(payload).encode(), method="POST")
            req.add_header("Content-Type", "application/json")
            req.add_header("Authorization", f"Bearer {PHOTON_TOKEN}")
            with urllib.request.urlopen(req, timeout=10) as r:
                r.read()
            print(f"  {G}[ok] delivered to Photon endpoint{Z}")
        except Exception as e:  # noqa: BLE001
            print(f"  {R}[x] Photon delivery failed: {e}{Z}")
    else:
        print(f"  {Y}(set PHOTON_URL + PHOTON_TOKEN to deliver for real){Z}")


def main():
    title("infra-act ALERT AGENT — Photon notifications for the administrator")
    print(f"watching cluster '{CLUSTER}' · notifying '{ADMIN}'"
          f" · photon={'configured' if PHOTON_URL else 'demo/log-only'}")

    photon_push("alert agent online",
                "Watching RoCE/GPU node health and remediation events.", "info")
    time.sleep(1.0)

    print(f"\n{B}==>{Z} t+0s  fabric healthy, NCCL traffic flowing...")
    time.sleep(1.0)

    print(f"{Y}==>{Z} t+3s  health probe detects PFC storm on gpu-node-03")
    photon_push("RoCE node unhealthy: gpu-node-03",
                "RoCEHealthy=PFCStorm(8000pps). Self-healing is remediating.",
                "critical")
    time.sleep(1.2)

    print(f"{Y}==>{Z} t+9s  remediation controller cordons the node")
    photon_push("Remediation: Cordoned gpu-node-03",
                "Node marked unschedulable while the fault persists.", "warning")
    time.sleep(1.2)

    print(f"{G}==>{Z} t+20s ECN/DCQCN restored line rate; fault clears")
    photon_push("RoCE node recovered: gpu-node-03",
                "All conditions healthy again — node back in service.", "info")

    title("Demo complete ✔")
    print("In-cluster, this runs as the infra-act-alert-agent Deployment and")
    print("delivers these same pushes to your Photon endpoint for the admin.")


if __name__ == "__main__":
    main()
