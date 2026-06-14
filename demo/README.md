# infra-act — Deployment Demo

A **self-contained, hardware-free demo** you can run on a laptop. It spins up a
local Kubernetes cluster with [kind](https://kind.sigs.k8s.io/), simulates RoCE/GPU
nodes (labels + fake `/sys` counters), deploys the **real** infra-act self-healing
controller + health probe, and lets you **inject a fault and watch the cluster heal
itself**.

> The production stack (NVIDIA GPU/Network/SR-IOV operators, real PFC/ECN/DCQCN on
> ConnectX NICs) needs bare-metal hardware. This demo exercises the *control plane*
> and *self-healing logic* so you can validate behavior anywhere.

---

## What the demo shows

1. **Dynamic provisioning (simulated)** — nodes get labeled as RoCE/GPU-capable and
   a `NetworkAttachmentDefinition` + `rdma/*`-style resource appear.
2. **RoCE tuning (dry-run)** — the `apply-roce-tuning.sh` logic runs against a mock
   `/sys` tree, printing the exact PFC/ECN/DCQCN commands it would apply.
3. **Self-healing loop** — the health probe writes node conditions; the remediation
   controller reacts with the escalating policy (cordon → drain → recover).
4. **Fault injection** — flip a node "unhealthy" and watch the controller cordon it,
   then mark it healthy and watch it auto-uncordon.

---

## Prerequisites

The bootstrap script checks/install-hints these. On macOS: `brew install kind kubectl helm docker`.

| Tool | Purpose |
|------|---------|
| docker (or podman) | container runtime for kind |
| kind | local Kubernetes-in-Docker cluster |
| kubectl | talk to the cluster |
| helm (optional) | render/install the chart |

---

## Quick start

```bash
cd demo

# 1) Create the kind cluster + simulate RoCE/GPU nodes
./demo.sh up

# 2) Deploy infra-act self-healing (probe + remediation controller, simulation mode)
./demo.sh deploy

# 3) Watch the cluster state (run in a second terminal)
./demo.sh watch

# 4) Inject a "PFC storm" fault on a worker and watch it get cordoned/drained
./demo.sh fault worker

# 5) Clear the fault and watch the node auto-recover (uncordon)
./demo.sh heal worker

# 6) Run the RoCE tuning logic against a mock NIC (dry-run, prints PFC/ECN/DCQCN)
./demo.sh roce-dryrun

# 7) Tear everything down
./demo.sh down
```

Or run the whole scripted tour automatically:

```bash
./demo.sh tour
```

---

## Files

| File | What it is |
|------|------------|
| `demo.sh` | the driver (up / deploy / fault / heal / watch / tour / down) |
| `kind-cluster.yaml` | 1 control-plane + 2 workers kind config |
| `simulated-nodes.yaml` | labels + a NetworkAttachmentDefinition + fake resources |
| `mock-sys/` | a fake `/sys/class/net/.../ecn` tree for the dry-run tuner |
| `k8s/` | simulation-mode manifests for the probe + controller |

See inline comments in `demo.sh` for exactly what each step does.
