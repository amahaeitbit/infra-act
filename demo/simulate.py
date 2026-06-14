#!/usr/bin/env python3
"""
infra-act — local in-process SIMULATOR (no Kubernetes, no Docker, no hardware)
=============================================================================
Demonstrates each individual system of infra-act on a single machine:

  System 1  RoCE fabric tuning (PFC / ECN / DCQCN)   -> see demo/roce-dryrun.sh
  System 2  Health probe        (measures a simulated fabric)
  System 3  Remediation controller (escalating self-healing state machine)
  System 4  End-to-end loop      (inject fault -> detect -> heal -> recover)

Run:
  python3 demo/simulate.py            # full guided tour of all systems
  python3 demo/simulate.py probe      # just the health probe
  python3 demo/simulate.py heal       # just the remediation state machine
  python3 demo/simulate.py loop       # the closed self-healing loop
"""
import sys
import time
import random

# ----- pretty printing -------------------------------------------------------
B, G, Y, R, C, Z = "\033[34m", "\033[32m", "\033[33m", "\033[31m", "\033[36m", "\033[0m"
def title(s): print(f"\n{C}{'='*70}{Z}\n{C}{s}{Z}\n{C}{'='*70}{Z}")
def info(s):  print(f"{B}==>{Z} {s}")
def ok(s):    print(f"{G}[ok]{Z} {s}")
def warn(s):  print(f"{Y}[!]{Z} {s}")
def bad(s):   print(f"{R}[x]{Z} {s}")


# ============================================================================
# A simulated RoCE/GPU node + fabric. Holds counters the probe reads.
# ============================================================================
class SimNode:
    def __init__(self, name):
        self.name = name
        self.link_up = True
        self.ib_active = True
        self.gpu_ok = True
        self.pfc_pause_per_sec = 5          # healthy baseline
        self.ecn_marked = 0
        self.cnp_handled = 0
        self.bw_gbps = 95.0
        self.unschedulable = False
        self.fenced = False

    # fault injectors
    def inject_pfc_storm(self):
        self.pfc_pause_per_sec = 8000        # way over threshold
        self.bw_gbps = 12.0
    def inject_link_down(self):
        self.link_up = False
    def clear_faults(self):
        self.link_up = True; self.ib_active = True; self.gpu_ok = True
        self.pfc_pause_per_sec = 5; self.bw_gbps = 95.0

    # normal traffic tick (ECN/DCQCN keeping things healthy)
    def tick_traffic(self):
        if self.link_up and self.pfc_pause_per_sec < 100:
            self.ecn_marked += random.randint(50, 200)
            self.cnp_handled += random.randint(40, 180)


# ============================================================================
# SYSTEM 2 — Health probe (mirrors self-healing/health-probe.sh logic)
# ============================================================================
THRESH_PFC = 1000
MIN_BW = 50

def health_probe(node: SimNode):
    """Returns dict of conditions + overall state, like the real probe writes."""
    conds = {}
    # RoCEHealthy
    if not node.link_up:
        conds["RoCEHealthy"] = ("False", "LinkDown")
    elif node.pfc_pause_per_sec > THRESH_PFC:
        conds["RoCEHealthy"] = ("False", f"PFCStorm({node.pfc_pause_per_sec}pps)")
    elif node.bw_gbps < MIN_BW:
        conds["RoCEHealthy"] = ("False", f"LowBandwidth({node.bw_gbps:.0f}Gbps)")
    else:
        conds["RoCEHealthy"] = ("True", "OK")
    # RDMADeviceHealthy
    conds["RDMADeviceHealthy"] = ("True", "PortACTIVE") if node.ib_active else ("False", "PortNotActive")
    # GPUHealthy
    conds["GPUHealthy"] = ("True", "DCGM-PASS") if node.gpu_ok else ("False", "DCGMUnhealthy")

    state = "healthy"
    if any(v[0] == "False" for v in conds.values()):
        state = "failed"
    return conds, state


# ============================================================================
# SYSTEM 3 — Remediation controller (mirrors remediation-controller.py)
# ============================================================================
STAGES = {
    1: "restart device-plugin + reapply RoCE tuning",
    2: "reset NIC (mlxfwreset)",
    3: "cordon node",
    4: "drain node (respect PDB/maxUnavailable)",
    5: "fence node (NHC reboot)",
}

class Remediator:
    def __init__(self, cooldown=1.0, fence_enabled=False):
        self.cooldown = cooldown
        self.fence_enabled = fence_enabled
        self.stage = 0
        self.last_action = 0.0

    def _next_stage(self):
        s = self.stage + 1
        if s == 5 and not self.fence_enabled:
            return None
        return s if s <= 5 else None

    def reconcile(self, node: SimNode, unhealthy_reason):
        now = time.time()
        if unhealthy_reason is None:
            if self.stage != 0:
                info(f"{node.name}: healthy again -> uncordon + reset to stage 0")
                node.unschedulable = False
                self.stage = 0
            return
        if now - self.last_action < self.cooldown:
            return
        nxt = self._next_stage()
        if nxt is None:
            warn(f"{node.name}: all stages exhausted (reason={unhealthy_reason})")
            return
        info(f"{node.name}: escalate to STAGE {nxt} — {STAGES[nxt]}  (reason={unhealthy_reason})")
        # apply side-effects
        if nxt == 3: node.unschedulable = True
        if nxt == 5: node.fenced = True
        self.stage = nxt
        self.last_action = now


# ============================================================================
# Demonstrations
# ============================================================================
def demo_probe():
    title("SYSTEM 2 — Health probe (reads a simulated RoCE fabric)")
    n = SimNode("gpu-node-01")
    info("Probing a HEALTHY node:")
    conds, state = health_probe(n)
    for k, (s, r) in conds.items():
        (ok if s == "True" else bad)(f"{k:20} = {s:5} ({r})")
    print(f"    overall: {G if state=='healthy' else R}{state}{Z}")

    print()
    info("Injecting a PFC storm, then probing again:")
    n.inject_pfc_storm()
    conds, state = health_probe(n)
    for k, (s, r) in conds.items():
        (ok if s == "True" else bad)(f"{k:20} = {s:5} ({r})")
    print(f"    overall: {G if state=='healthy' else R}{state}{Z}")


def demo_heal():
    title("SYSTEM 3 — Remediation controller (escalation state machine)")
    n = SimNode("gpu-node-02")
    rem = Remediator(cooldown=0.0, fence_enabled=True)
    n.inject_pfc_storm()
    info("Node is unhealthy; watch the controller escalate one stage at a time:")
    for _ in range(6):
        conds, _ = health_probe(n)
        reason = next((r for c,(s,r) in conds.items() if s == "False"), None)
        rem.reconcile(n, reason)
        time.sleep(0.3)
    print(f"    final stage: {rem.stage}  unschedulable={n.unschedulable}  fenced={n.fenced}")


def demo_loop():
    title("SYSTEM 4 — Closed self-healing loop (detect -> heal -> recover)")
    n = SimNode("gpu-node-03")
    rem = Remediator(cooldown=0.0, fence_enabled=False)
    info("t0: cluster healthy, traffic flowing (ECN/DCQCN nominal)")
    for t in range(1, 13):
        n.tick_traffic()
        if t == 3:
            warn("t3: INJECT PFC storm on gpu-node-03")
            n.inject_pfc_storm()
        if t == 8:
            ok("t8: operator/ECN tuning fixes congestion -> clear fault")
            n.clear_faults()
        conds, state = health_probe(n)
        reason = next((r for c,(s,r) in conds.items() if s == "False"), None)
        rem.reconcile(n, reason)
        marker = f"ECN={n.ecn_marked} CNP={n.cnp_handled} PFC={n.pfc_pause_per_sec}pps BW={n.bw_gbps:.0f}G"
        color = G if state == "healthy" else R
        print(f"  t{t:<2} state={color}{state:7}{Z} stage={rem.stage} cordoned={str(n.unschedulable):5} | {marker}")
        time.sleep(0.4)
    ok("Loop complete: fault detected, escalated, then auto-recovered (uncordoned).")


def demo_all():
    title("infra-act — RUNNING EACH INDIVIDUAL SYSTEM (no cluster / no hardware)")
    print("System 1 (RoCE PFC/ECN/DCQCN tuning) -> run:  bash demo/roce-dryrun.sh mlx5_0")
    demo_probe()
    demo_heal()
    demo_loop()
    title("All systems demonstrated ✔")
    print("Next: on macOS 13+/Linux with Docker, run  make demo  for the real kind-cluster version.")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "all"
    {"probe": demo_probe, "heal": demo_heal, "loop": demo_loop, "all": demo_all}.get(cmd, demo_all)()
