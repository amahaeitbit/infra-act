# infra-act — Architecture

## 1. Goals

`infra-act` provides a self-managing GPU networking substrate for Kubernetes that is:

- **Dynamic** — capacity (SR-IOV VFs, RDMA devices, IPs) is created and reclaimed by
  operators reacting to node and workload state, not by hand.
- **Flexible** — a single `values.yaml` drives NIC selectors, VF counts, MTU, DSCP/PCP
  classes, and DCQCN parameters. No template edits to retarget hardware.
- **Self-healing** — health is continuously measured; a controller remediates faults
  (restart device plugins, cordon/drain, reset NIC, fence node) without an operator.

## 2. Logical stack

```
┌──────────────────────────────────────────────────────────────────────┐
│  Workloads:  NCCL / distributed training / inference  (Pods)          │
│  - request: nvidia.com/gpu, rdma/rdma_shared_devices_a                 │
│  - annotate: k8s.v1.cni.cncf.io/networks: roce-sriov-net              │
└───────────────┬──────────────────────────────────┬───────────────────┘
                │                                   │
        ┌───────▼────────┐                  ┌───────▼─────────┐
        │  Multus CNI    │                  │  NVIDIA GPU     │
        │  + whereabouts │                  │  Operator       │
        │  (extra NIC)   │                  │ (driver,plugin, │
        └───────┬────────┘                  │  DCGM, MIG)     │
                │                            └─────────────────┘
   ┌────────────▼─────────────┐
   │ SR-IOV Network Operator  │   ┌────────────────────────────┐
   │ - SriovNetworkNodePolicy │   │ NVIDIA Network Operator    │
   │ - VF provisioning        │   │ - OFED driver              │
   │ - sriov-device-plugin    │   │ - RDMA shared device plugin│
   └────────────┬─────────────┘   │ - NV peer memory / GPUDirect│
                │                  └─────────────┬──────────────┘
        ┌───────▼──────────────────────────────▼────────┐
        │   ConnectX-5/6/7 NIC  (Physical + Virtual Fn)  │
        │   PFC priority 3 · ECN/DCQCN enabled · MTU 9000│
        └───────────────────────┬────────────────────────┘
                                │  RoCEv2 (UDP/IP, DSCP 26)
                ┌───────────────▼────────────────┐
                │  Leaf/Spine switch fabric       │
                │  PFC on CoS3 · WRED+ECN marking │
                └─────────────────────────────────┘
```

## 3. Components

### 3.1 NVIDIA GPU Operator
Manages the GPU software lifecycle: driver, container toolkit, `k8s-device-plugin`,
DCGM + `dcgm-exporter` (telemetry), node feature discovery, and optional MIG.
Exposes `nvidia.com/gpu` and (with GPUDirect RDMA) enables zero-copy GPU↔NIC transfers.

### 3.2 NVIDIA Network Operator
Manages the RDMA stack: MOFED/OFED driver (`NicClusterPolicy`), the **RDMA shared
device plugin** (exposes `rdma/rdma_shared_devices_a`), the secondary CNI plumbing,
and **nv-peer-mem** for GPUDirect RDMA. Works hand-in-hand with the SR-IOV operator.

### 3.3 SR-IOV Network Operator
Creates Virtual Functions on the ConnectX PF via `SriovNetworkNodePolicy`, binds them
to `vfio`/`netdevice`, and advertises them through the SR-IOV device plugin. The
`SriovNetwork` CRD creates a Multus-consumable NetworkAttachmentDefinition.

### 3.4 Multus + whereabouts
Multus attaches a *second* interface (the RoCE VF) to GPU pods. `whereabouts` provides
cluster-wide IPAM so each VF gets a unique address from a configured pool.

### 3.5 RoCE fabric tuning (PFC/ECN/DCQCN)
Applied by a privileged DaemonSet (`roce-config/`) that runs `mlnx_qos`, `cma_roce_tos`,
and writes `/sys/class/net/*/ecn/roce_np|roce_rp` sysfs knobs. See
[`roce-tuning.md`](roce-tuning.md). The switch side is documented for NVIDIA Cumulus /
generic DCB.

### 3.6 Self-healing layer
- A **health DaemonSet** probes link state, PFC counters, RDMA reachability
  (`ibping`/`ib_write_bw` loopback), and GPU health (DCGM), writing results to node
  labels/conditions.
- A **remediation controller** watches those conditions and applies an escalating
  policy: restart device plugin → reset NIC → cordon → drain → fence.
See [`self-healing.md`](self-healing.md).

## 4. Resource & data flow (dynamic provisioning)

1. Operator installs → DaemonSets land on labeled nodes (`feature.node.../sriov=true`).
2. `SriovNetworkNodePolicy` creates N VFs per PF; device plugin advertises them.
3. A GPU pod is scheduled requesting `nvidia.com/gpu` + `rdma/...` and a Multus net.
4. Multus + whereabouts attach a VF and assign an IP from the pool.
5. RoCE DaemonSet has already marked the VF lossless (PFC/ECN/DCQCN).
6. NCCL discovers the RDMA device and runs GPUDirect RDMA across the fabric.
7. Health probes continuously verify the path; faults trigger remediation.

## 5. Namespaces

| Namespace | Holds |
|-----------|-------|
| `gpu-operator` | NVIDIA GPU Operator + DCGM |
| `network-operator` | NVIDIA Network Operator + NicClusterPolicy |
| `sriov-network-operator` | SR-IOV operator, policies, device plugin |
| `infra-act` | RoCE tuning DaemonSet, self-healing controllers, dashboards |

## 6. Observability

- `dcgm-exporter` → GPU metrics
- `node-exporter` + custom RoCE textfile collector → PFC pause counters, ECN-marked
  packets, RDMA errors (`/sys/class/infiniband/*/ports/*/counters`)
- Alerts wired to the remediation controller via node conditions.
