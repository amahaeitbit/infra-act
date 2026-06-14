# infra-act

**Dynamic, flexible, and self-healing GPU networking infrastructure for Kubernetes — built on RDMA / RoCEv2 with PFC, ECN, and DCQCN.**

`infra-act` is a production-style reference deployment for running high-performance,
lossless GPU workloads (NCCL, distributed training, inference) on bare-metal /
on-prem Kubernetes clusters equipped with **NVIDIA ConnectX** NICs and NVIDIA GPUs.

It wires together the full stack:

| Layer | Component |
|-------|-----------|
| GPU lifecycle | **NVIDIA GPU Operator** (driver, device-plugin, DCGM, MIG, toolkit) |
| RDMA / NIC lifecycle | **NVIDIA Network Operator** (OFED, RDMA shared device plugin, NV Peer Memory) |
| SR-IOV virtual functions | **SR-IOV Network Operator** (VF provisioning, device plugin) |
| Multi-NIC pods | **Multus CNI** + **whereabouts** IPAM |
| Lossless fabric | **PFC (802.1Qbb)**, **ECN**, **DCQCN** tuned end-to-end |
| Scale-out fabric | **BGP EVPN** leaf-spine (eBGP + ECMP + BFD) + **path monitoring** |
| Self-healing | Health DaemonSet + remediation controller + NHC-style node fencing |
| Notifications | **Alert agent** → **Photon** push to the administrator |


---

## Why PFC + ECN + DCQCN?

RoCEv2 carries RDMA over UDP/IP. RDMA is intolerant of packet loss, so the fabric
must be made **lossless** and **congestion-aware**:

- **PFC (Priority Flow Control / IEEE 802.1Qbb)** — per-priority PAUSE frames stop a
  link from dropping packets when a queue fills. Applied only to the RoCE priority
  (typically PCP/DSCP class 3) so other traffic is unaffected.
- **ECN (Explicit Congestion Notification)** — switches mark the IP ECN bits when a
  queue crosses a threshold (WRED/RED) instead of dropping. The receiver NIC turns
  marked packets into **CNPs** (Congestion Notification Packets).
- **DCQCN (Data Center Quantized Congestion Notification)** — the rate-control loop
  on the ConnectX NIC. It reacts to CNPs by throttling the sender, then probes back
  up. This keeps PFC as a rare "last resort" and avoids congestion spreading / head-of-line
  blocking.

See [`docs/roce-tuning.md`](docs/roce-tuning.md) for the full tuning guide.

---

## Repository layout

```
infra-act/
├── README.md
├── Makefile                      # one-touch install / verify / teardown targets
├── docs/
│   ├── architecture.md           # end-to-end design + diagram
│   ├── roce-tuning.md            # PFC / ECN / DCQCN deep dive + values
│   └── self-healing.md          # health model and remediation flows
├── helm/infra-act/               # umbrella Helm chart (templated, env-overridable)
│   ├── Chart.yaml
│   ├── values.yaml
│   └── templates/
├── manifests/                    # raw, GitOps-friendly manifests (kustomize layout)
│   ├── 00-operators/
│   ├── 01-network/
│   └── 02-workloads/
├── roce-config/                  # NIC + switch tuning (PFC/ECN/DCQCN)
├── self-healing/                 # DaemonSet probe + remediation controller
└── scripts/                      # preflight, install, verification helpers
```

---

## Tooling setup (Docker / Kubernetes)

Install the local tooling (docker/colima, kind, kubectl, helm) in one step — see
[`SETUP.md`](SETUP.md) for details and the macOS notes:

```bash
make setup          # install docker/colima, kind, kubectl, helm + start runtime
make setup-check    # report what's installed
make lint           # render/validate the chart (no cluster needed)
make demo-dryrun    # preview the PFC/ECN/DCQCN tuning (no cluster, no hardware)
```

A hardware-free, end-to-end **self-healing demo** runs on a local kind cluster — see
[`demo/README.md`](demo/README.md):

```bash
make demo           # kind cluster + inject a fault + watch it auto-heal
```

**LIVE Docker demo** — six real containers (fabric-sim, probe, path-monitor,
remediation, alert-agent, photon-mock) run the full detect → alert → heal →
recover loop with a live web dashboard. No Kubernetes/GPU/RDMA needed. See
[`demo/docker/README.md`](demo/docker/README.md):

```bash
make demo-live              # build + start the 6-container stack
open http://localhost:9099  # live Photon notification dashboard
make demo-live-fault        # inject a fault and watch it auto-heal
make demo-live-down         # tear it all down
```


Visual flows (setup, deploy, data path, self-healing loop):
[`docs/flow-diagram.md`](docs/flow-diagram.md).

**Interactive web console** — a polished, Anthropic-styled UI with three pages:
- [`ui/index.html`](ui/index.html) — live console: fabric telemetry (throughput,
  ECN/CNP, PFC), RoCE node health, and the self-healing escalation. Inject a fault
  and watch it heal in real time.
- [`ui/architecture.html`](ui/architecture.html) — a detailed, animated flow diagram
  of the full stack and the PFC/ECN/DCQCN congestion-control loop.
- [`ui/about.html`](ui/about.html) — project overview, the three pillars, and the
  congestion-control trio explained.

```bash
make ui             # opens the console (navigate to Architecture / About from the top nav)
```



## Quick start

> Prereqs: a Kubernetes cluster (>=1.27), `kubectl`, `helm` (>=3.12), nodes with
> ConnectX-5/6/7 NICs and NVIDIA GPUs, and cluster-admin access.

```bash
# 1. Validate the cluster + hardware is ready
make preflight


# 2. Install operators (GPU, Network, SR-IOV, Multus)
make operators

# 3. Apply RoCE network policies (SR-IOV VFs, RDMA, Multus nets, IP pools)
make network

# 4. Apply the lossless fabric tuning (PFC/ECN/DCQCN on the NICs)
make roce-tune

# 5. Deploy self-healing controllers
make self-healing

# 6. Verify RDMA + run an NCCL all-reduce smoke test
make verify
```

Or install everything through the umbrella chart:

```bash
helm upgrade --install infra-act ./helm/infra-act \
  --namespace infra-act --create-namespace \
  -f helm/infra-act/values.yaml
```

---

## Design goals

- **Dynamic** — SR-IOV VFs, RDMA devices, and IPs are provisioned on demand by
  operators; workloads just request the resource (`rdma/rdma_shared_devices_a`,
  `nvidia.com/gpu`) and a Multus network annotation.
- **Flexible** — everything is values-driven. Swap NIC selectors, DSCP/PCP classes,
  VF counts, MTU, and DCQCN parameters without touching templates.
- **Self-healing** — continuous RDMA/link/GPU health probes feed a remediation
  controller that cordons, drains, restarts device plugins, or fences nodes
  automatically.

See [`docs/architecture.md`](docs/architecture.md) to go deeper.
