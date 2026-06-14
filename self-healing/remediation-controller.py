#!/usr/bin/env python3
"""
infra-act remediation controller
=================================
Watches node conditions written by the health probe and applies an *escalating,
idempotent* remediation policy with cooldowns. Least-invasive actions first; a
node is never escalated faster than `COOLDOWN_SECONDS`, and no more than
`MAX_UNAVAILABLE` nodes are disrupted at once.

Stages
------
  1  restart device plugin pod  +  reapply RoCE tuning   (soft)
  2  reset NIC (mlxfwreset / link bounce)
  3  cordon
  4  drain (respecting PDBs)
  5  fence (label for out-of-band reboot via NHC / MachineHealthCheck)

The controller reads cluster state via the Kubernetes API using the in-cluster
ServiceAccount. It is intentionally dependency-light (uses the `kubernetes`
client if present, else falls back to raw REST via urllib).
"""

import os
import time
import json
import ssl
import urllib.request
import urllib.error

# ----------------------------------------------------------------------------
# Config from env (populated by the Helm chart from values.selfHealing.*)
# ----------------------------------------------------------------------------
COOLDOWN = int(os.getenv("COOLDOWN_SECONDS", "300"))
MAX_UNAVAILABLE = int(os.getenv("MAX_UNAVAILABLE", "1"))

STAGES_ENABLED = {
    1: os.getenv("STAGE_RESTART_DEVICE_PLUGIN", "true").lower() == "true"
       or os.getenv("STAGE_REAPPLY_ROCE_TUNING", "true").lower() == "true",
    2: os.getenv("STAGE_RESET_NIC", "true").lower() == "true",
    3: os.getenv("STAGE_CORDON", "true").lower() == "true",
    4: os.getenv("STAGE_DRAIN", "true").lower() == "true",
    5: os.getenv("STAGE_FENCE", "false").lower() == "true",
}

WATCHED_CONDITIONS = ("RoCEHealthy", "RDMADeviceHealthy", "GPUHealthy",
                      "BGPHealthy", "PathHealthy")

NAMESPACE = os.getenv("NAMESPACE", "infra-act")

API = "https://kubernetes.default.svc"
SA = "/var/run/secrets/kubernetes.io/serviceaccount"
TOKEN = None
CTX = ssl.create_default_context(cafile=f"{SA}/ca.crt") if os.path.exists(f"{SA}/ca.crt") else None

# node -> {"stage": int, "last_action": epoch}
state = {}


def log(*a):
    print("[remediation]", *a, flush=True)


def token():
    global TOKEN
    if TOKEN is None and os.path.exists(f"{SA}/token"):
        with open(f"{SA}/token") as f:
            TOKEN = f.read().strip()
    return TOKEN or ""


def api(method, path, body=None):
    url = f"{API}{path}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", f"Bearer {token()}")
    if method == "PATCH":
        req.add_header("Content-Type", "application/strategic-merge-patch+json")
    else:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, context=CTX, timeout=15) as r:
            return json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        log(f"API {method} {path} -> {e.code} {e.reason}")
    except Exception as e:  # noqa: BLE001
        log(f"API {method} {path} error: {e}")
    return {}


# ----------------------------------------------------------------------------
# Cluster helpers
# ----------------------------------------------------------------------------
def list_nodes():
    return api("GET", "/api/v1/nodes").get("items", [])


def node_unhealthy(node):
    """Return a reason string if any watched condition is False, else None."""
    conds = {c["type"]: c for c in node.get("status", {}).get("conditions", [])}
    for ct in WATCHED_CONDITIONS:
        c = conds.get(ct)
        if c and c.get("status") == "False":
            return f"{ct}:{c.get('reason', 'Unknown')}"
    return None


def currently_disrupted():
    """Count nodes we have already cordoned/drained/fenced (stage >= 3)."""
    return sum(1 for s in state.values() if s["stage"] >= 3)


# ----------------------------------------------------------------------------
# Remediation actions (each returns True if it issued an action)
# ----------------------------------------------------------------------------
def restart_device_plugin(node_name):
    log(f"[stage1] restart device-plugin pods on {node_name}")
    pods = api("GET",
               "/api/v1/pods?labelSelector=app%3Dsriov-device-plugin").get("items", [])
    for p in pods:
        if p.get("spec", {}).get("nodeName") == node_name:
            ns = p["metadata"]["namespace"]
            name = p["metadata"]["name"]
            api("DELETE", f"/api/v1/namespaces/{ns}/pods/{name}")
            log(f"  deleted pod {ns}/{name} (will be recreated)")
    return True


def reapply_roce_tuning(node_name):
    log(f"[stage1] kick roce-tune DaemonSet pod on {node_name}")
    pods = api("GET",
               "/api/v1/pods?labelSelector=app.kubernetes.io%2Fcomponent%3Droce-tune"
               ).get("items", [])
    for p in pods:
        if p.get("spec", {}).get("nodeName") == node_name:
            ns = p["metadata"]["namespace"]
            name = p["metadata"]["name"]
            api("DELETE", f"/api/v1/namespaces/{ns}/pods/{name}")
            log(f"  restarted roce-tune pod {ns}/{name}")
    return True


def reset_nic(node_name):
    # NIC reset must be performed on-host; we signal it via a node annotation that
    # a privileged DaemonSet (or node agent) watches and executes (mlxfwreset).
    log(f"[stage2] request NIC reset on {node_name}")
    api("PATCH", f"/api/v1/nodes/{node_name}",
        {"metadata": {"annotations": {"infra-act.io/request-nic-reset":
                                      str(int(time.time()))}}})
    return True


def cordon(node_name):
    log(f"[stage3] cordon {node_name}")
    api("PATCH", f"/api/v1/nodes/{node_name}", {"spec": {"unschedulable": True}})
    emit_event(node_name, "Cordoned", "infra-act cordoned unhealthy RoCE node")
    return True


def drain(node_name):
    log(f"[stage4] drain {node_name}")
    pods = api("GET", "/api/v1/pods?fieldSelector=spec.nodeName%3D" + node_name
               ).get("items", [])
    for p in pods:
        meta = p["metadata"]
        ns, name = meta["namespace"], meta["name"]
        # skip mirror/daemonset pods
        owners = meta.get("ownerReferences", [])
        if any(o.get("kind") == "DaemonSet" for o in owners):
            continue
        if ns in ("kube-system",):
            continue
        api("POST", f"/api/v1/namespaces/{ns}/pods/{name}/eviction",
            {"apiVersion": "policy/v1", "kind": "Eviction",
             "metadata": {"name": name, "namespace": ns}})
        log(f"  evicted {ns}/{name}")
    emit_event(node_name, "Drained", "infra-act drained unhealthy RoCE node")
    return True


def fence(node_name):
    log(f"[stage5] fence {node_name} (label for NHC/MachineHealthCheck reboot)")
    api("PATCH", f"/api/v1/nodes/{node_name}",
        {"metadata": {"labels": {"infra-act.io/fence": "true"}}})
    emit_event(node_name, "Fenced", "infra-act marked node for out-of-band reboot")
    return True


def emit_event(node_name, reason, message):
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    api("POST", f"/api/v1/namespaces/{NAMESPACE}/events", {
        "metadata": {"generateName": "infra-act-"},
        "involvedObject": {"kind": "Node", "name": node_name},
        "reason": reason, "message": message, "type": "Warning",
        "source": {"component": "infra-act-remediation-controller"},
        "firstTimestamp": now, "lastTimestamp": now,
    })


STAGE_ACTIONS = {
    1: lambda n: (restart_device_plugin(n), reapply_roce_tuning(n)),
    2: reset_nic,
    3: cordon,
    4: drain,
    5: fence,
}


def next_enabled_stage(stage):
    s = stage + 1
    while s <= 5 and not STAGES_ENABLED.get(s, False):
        s += 1
    return s if s <= 5 else None


def remediate(node_name, reason):
    st = state.setdefault(node_name, {"stage": 0, "last_action": 0})
    now = time.time()
    if now - st["last_action"] < COOLDOWN:
        return  # respect cooldown; give the last action time to take effect

    target = next_enabled_stage(st["stage"])
    if target is None:
        log(f"{node_name}: all stages exhausted (reason={reason})")
        return

    # Respect the disruption budget for cordon/drain/fence.
    if target >= 3 and currently_disrupted() >= MAX_UNAVAILABLE and st["stage"] < 3:
        log(f"{node_name}: holding at stage {st['stage']} — MAX_UNAVAILABLE reached")
        return

    log(f"{node_name}: escalate to stage {target} (reason={reason})")
    action = STAGE_ACTIONS[target]
    action(node_name)
    st["stage"] = target
    st["last_action"] = now


def recover(node_name):
    st = state.get(node_name)
    if not st or st["stage"] == 0:
        return
    log(f"{node_name}: healthy again — uncordon + reset to stage 0")
    api("PATCH", f"/api/v1/nodes/{node_name}", {"spec": {"unschedulable": False}})
    api("PATCH", f"/api/v1/nodes/{node_name}",
        {"metadata": {"labels": {"infra-act.io/fence": None}}})
    state[node_name] = {"stage": 0, "last_action": 0}


def reconcile():
    for node in list_nodes():
        name = node["metadata"]["name"]
        # only manage RoCE/GPU nodes
        labels = node["metadata"].get("labels", {})
        if "feature.node.kubernetes.io/pci-15b3.present" not in labels and \
           "nvidia.com/gpu.present" not in labels:
            continue
        reason = node_unhealthy(node)
        if reason:
            remediate(name, reason)
        else:
            recover(name)


def main():
    log(f"starting (cooldown={COOLDOWN}s max_unavailable={MAX_UNAVAILABLE} "
        f"stages={[k for k,v in STAGES_ENABLED.items() if v]})")
    while True:
        try:
            reconcile()
        except Exception as e:  # noqa: BLE001
            log("reconcile error:", e)
        time.sleep(15)


if __name__ == "__main__":
    main()
