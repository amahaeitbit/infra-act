# Self-Healing Model

`infra-act` treats GPU + RDMA health as a continuous control loop. The goal is to keep
the *usable* fabric healthy with zero human intervention for common faults.

## 1. What can break (and how we detect it)

| Fault | Symptom | Detector |
|-------|---------|----------|
| Link down / flapping | `operstate != up`, carrier changes | health probe (sysfs) |
| PFC storm / deadlock | pause frames spike, throughput collapses | probe (ethtool counters) |
| Excessive ECN/CNP | sustained high `np_ecn_marked` + low BW | probe (IB counters) |
| RDMA device gone | `rdma/...` resource count drops to 0 | probe (device plugin) |
| GPU Xid / ECC / thermal | DCGM health != PASS | probe (DCGM) |
| Device plugin crashloop | allocatable resources missing | remediation controller |
| Driver/firmware mismatch | OFED/driver not ready | NicClusterPolicy status |

## 2. Health probe (DaemonSet)

`self-healing/health-daemonset.yaml` runs `self-healing/health-probe.sh` every 30s on
each RoCE/GPU node. It writes results as **node conditions** and **labels**:

```
node.status.conditions:
  - type: RoCEHealthy        status: "True"|"False"   reason: PFCStorm|LinkDown|...
  - type: RDMADeviceHealthy  status: "True"|"False"
  - type: GPUHealthy         status: "True"|"False"
labels:
  infra-act.io/roce-state: healthy|degraded|failed
```

Checks performed:
- Link state per RoCE iface (`/sys/class/net/*/operstate`, carrier transitions).
- PFC pause-frame *rate* (delta over interval) vs threshold.
- ECN-marked / CNP delta sanity (rising marks with collapsed BW = trouble).
- RDMA reachability: `ib_write_bw` loopback / `ibstat` port `ACTIVE`.
- GPU: `dcgmi health -c` (or reads DCGM exporter health metric).

## 3. Remediation controller

`self-healing/remediation-controller.py` watches node conditions and applies an
**escalating, idempotent** policy with cooldowns so it never thrashes:

```
Stage 0  Observe         → record event, no action
Stage 1  Soft remediate  → restart sriov/rdma device-plugin pod on node
                           → re-apply RoCE tuning (kick roce-tune DaemonSet pod)
Stage 2  Reset NIC        → mlxfwreset / bounce the PF link (drain RDMA first)
Stage 3  Cordon           → mark node unschedulable, alert
Stage 4  Drain            → evict workloads (respecting PDBs) to healthy nodes
Stage 5  Fence            → label node for out-of-band reboot (NHC/MachineHealthCheck)
```

Escalation rules:
- Each stage only fires after the previous failed to clear the condition within a
  `cooldown` window (default 5m).
- Stages are gated by `maxUnavailable` so we never drain the whole pool.
- Everything emits Kubernetes Events + Prometheus counters for auditability.

```
condition False  ──► Stage1 ──(still False after cooldown)──► Stage2 ──► ... ──► Stage5
        │                                                                        │
        └────────────── condition clears at any point ──► reset to Stage0 ───────┘
```

## 4. Why this is "self-healing" not just "monitoring"

- The probe and controller form a **closed loop**: detect → act → re-measure → escalate
  or reset.
- Actions are **least-invasive-first** (restart a pod before draining a node).
- It respects **PodDisruptionBudgets** and a global `maxUnavailable` so healing never
  causes an outage worse than the fault.
- It is **declarative**: thresholds, cooldowns, and stage toggles all come from
  `values.yaml`.

## 5. Integration with cluster-level tools

- Pairs naturally with **Node Health Check (NHC)** / **Machine Health Check** for the
  final fencing/reboot stage.
- Telemetry exported for **Prometheus/Grafana**; alerts can also page humans for
  Stage 3+ events.
