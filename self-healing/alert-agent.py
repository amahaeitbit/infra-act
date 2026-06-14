#!/usr/bin/env python3
"""
infra-act alert agent
======================
An autonomous agent that *interacts* with the cluster (watches RoCE/GPU node
health + remediation events) and notifies the administrator via **Photon push
notifications**.

It complements the remediation-controller:
  - remediation-controller  -> ACTS on faults (restart/reset/cordon/drain/fence)
  - alert-agent             -> OBSERVES + NOTIFIES a human (Photon push)

The agent is intentionally dependency-light: it talks to the Kubernetes API and
the Photon notification endpoint over plain HTTPS (urllib), so it runs on a stock
`python:3-slim` image with no pip installs.

Photon
------
"Photon" here is a lightweight push-notification service reached over HTTP. The
agent POSTs a JSON message to `PHOTON_URL` with a token. The payload shape is
compatible with most push services (title/message/priority); adapt `photon_send`
if your Photon endpoint differs.

Environment
-----------
  PHOTON_URL        Photon push endpoint (e.g. https://photon.example.com/api/push)
  PHOTON_TOKEN      API token / app key for Photon
  PHOTON_USER       target user/device key (the administrator)
  ADMIN_NAME        friendly admin name (default "admin")
  POLL_SECONDS      how often to reconcile (default 20)
  MIN_SEVERITY      info|warning|critical — minimum severity to notify (default warning)
  DEDUP_SECONDS     suppress repeat alerts for the same key (default 600)
  CLUSTER_NAME      label included in every alert (default "infra-act")
"""
import os
import time
import json
import ssl
import urllib.request
import urllib.error

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
PHOTON_URL = os.getenv("PHOTON_URL", "").strip()
PHOTON_TOKEN = os.getenv("PHOTON_TOKEN", "").strip()
PHOTON_USER = os.getenv("PHOTON_USER", "").strip()
ADMIN_NAME = os.getenv("ADMIN_NAME", "admin")
POLL_SECONDS = int(os.getenv("POLL_SECONDS", "20"))
DEDUP_SECONDS = int(os.getenv("DEDUP_SECONDS", "600"))
CLUSTER_NAME = os.getenv("CLUSTER_NAME", "infra-act")
MIN_SEVERITY = os.getenv("MIN_SEVERITY", "warning").lower()

SEV_RANK = {"info": 0, "warning": 1, "critical": 2}
WATCHED_CONDITIONS = ("RoCEHealthy", "RDMADeviceHealthy", "GPUHealthy",
                      "BGPHealthy", "PathHealthy")


API = "https://kubernetes.default.svc"
SA = "/var/run/secrets/kubernetes.io/serviceaccount"
CTX = ssl.create_default_context(cafile=f"{SA}/ca.crt") if os.path.exists(f"{SA}/ca.crt") else None
_TOKEN = None

# de-dup memory: key -> last_sent_epoch
_sent = {}
# remembered node states so we can detect transitions + send recovery notices
_node_state = {}


def log(*a):
    print("[alert-agent]", *a, flush=True)


# ---------------------------------------------------------------------------
# Kubernetes API (read-only)
# ---------------------------------------------------------------------------
def k8s_token():
    global _TOKEN
    if _TOKEN is None and os.path.exists(f"{SA}/token"):
        with open(f"{SA}/token") as f:
            _TOKEN = f.read().strip()
    return _TOKEN or ""


def k8s_get(path):
    req = urllib.request.Request(f"{API}{path}", method="GET")
    req.add_header("Authorization", f"Bearer {k8s_token()}")
    try:
        with urllib.request.urlopen(req, context=CTX, timeout=15) as r:
            return json.loads(r.read().decode() or "{}")
    except Exception as e:  # noqa: BLE001
        log(f"k8s GET {path} error: {e}")
        return {}


def list_nodes():
    return k8s_get("/api/v1/nodes").get("items", [])


def recent_events():
    # Warning events from the infra-act namespace (emitted by the controller)
    return k8s_get("/api/v1/namespaces/infra-act/events").get("items", [])


# ---------------------------------------------------------------------------
# Photon push notification
# ---------------------------------------------------------------------------
def photon_send(title, message, severity="warning"):
    """POST a push notification to Photon. Falls back to logging if unconfigured."""
    prio = {"info": -1, "warning": 0, "critical": 1}.get(severity, 0)
    payload = {
        "token": PHOTON_TOKEN,
        "user": PHOTON_USER,
        "title": f"[{CLUSTER_NAME}] {title}",
        "message": message,
        "priority": prio,
        "severity": severity,
        "tags": ["infra-act", "roce", severity],
        "timestamp": int(time.time()),
    }
    if not PHOTON_URL or not PHOTON_TOKEN:
        log(f"(photon not configured) would notify {ADMIN_NAME}: "
            f"[{severity}] {title} — {message}")
        return
    data = json.dumps(payload).encode()
    req = urllib.request.Request(PHOTON_URL, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Authorization", f"Bearer {PHOTON_TOKEN}")
    try:
        with urllib.request.urlopen(req, context=CTX, timeout=15) as r:
            r.read()
        log(f"photon -> {ADMIN_NAME}: [{severity}] {title}")
    except urllib.error.HTTPError as e:
        log(f"photon HTTP {e.code}: {e.reason}")
    except Exception as e:  # noqa: BLE001
        log(f"photon send error: {e}")


def notify(key, title, message, severity):
    """Severity-gated, de-duplicated notification."""
    if SEV_RANK.get(severity, 1) < SEV_RANK.get(MIN_SEVERITY, 1):
        return
    now = time.time()
    if now - _sent.get(key, 0) < DEDUP_SECONDS:
        return
    _sent[key] = now
    photon_send(title, message, severity)


# ---------------------------------------------------------------------------
# Detection logic
# ---------------------------------------------------------------------------
def node_problem(node):
    """Return (severity, reason) if a watched condition is False, else None."""
    conds = {c["type"]: c for c in node.get("status", {}).get("conditions", [])}
    for ct in WATCHED_CONDITIONS:
        c = conds.get(ct)
        if c and c.get("status") == "False":
            reason = c.get("reason", "Unknown")
            sev = "critical" if ct in ("RoCEHealthy", "RDMADeviceHealthy") else "warning"
            return sev, f"{ct}={reason}"
    return None


def reconcile():
    for node in list_nodes():
        name = node["metadata"]["name"]
        labels = node["metadata"].get("labels", {})
        if "feature.node.kubernetes.io/pci-15b3.present" not in labels and \
           "nvidia.com/gpu.present" not in labels:
            continue

        problem = node_problem(node)
        cordoned = node.get("spec", {}).get("unschedulable", False)
        prev = _node_state.get(name, {"healthy": True})

        if problem:
            sev, reason = problem
            extra = " · node CORDONED" if cordoned else ""
            notify(
                key=f"{name}:{reason}",
                title=f"RoCE node unhealthy: {name}",
                message=f"{reason}{extra}. Self-healing is remediating; check the console.",
                severity=sev,
            )
            _node_state[name] = {"healthy": False, "reason": reason}
        else:
            # recovery transition -> send an info "resolved" notice
            if not prev.get("healthy", True):
                notify(
                    key=f"{name}:resolved:{int(time.time()//DEDUP_SECONDS)}",
                    title=f"RoCE node recovered: {name}",
                    message="All conditions healthy again — node back in service.",
                    severity="info",
                )
            _node_state[name] = {"healthy": True}

    # surface remediation Events the controller emitted (cordon/drain/fence)
    for ev in recent_events():
        reason = ev.get("reason", "")
        if reason in ("Cordoned", "Drained", "Fenced"):
            obj = ev.get("involvedObject", {}).get("name", "?")
            uid = ev.get("metadata", {}).get("uid", obj + reason)
            sev = "critical" if reason in ("Drained", "Fenced") else "warning"
            notify(
                key=f"event:{uid}",
                title=f"Remediation: {reason} {obj}",
                message=ev.get("message", f"{reason} on {obj}"),
                severity=sev,
            )


def main():
    log(f"starting (cluster={CLUSTER_NAME} admin={ADMIN_NAME} "
        f"min_severity={MIN_SEVERITY} photon={'configured' if PHOTON_URL else 'log-only'})")
    photon_send("alert agent online",
                f"infra-act alert agent started, watching RoCE/GPU health for {ADMIN_NAME}.",
                "info")
    while True:
        try:
            reconcile()
        except Exception as e:  # noqa: BLE001
            log("reconcile error:", e)
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
