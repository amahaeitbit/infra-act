#!/usr/bin/env bash
# =============================================================================
# infra-act verify — confirm the GPU/RoCE stack is healthy end-to-end.
# Read-only. Run after installing operators + network + roce-tune.
# =============================================================================
set -uo pipefail

NS="${INFRA_ACT_NS:-infra-act}"
sec() { echo; echo "== $* =="; }

sec "Operators / pods"
kubectl get pods -n gpu-operator 2>/dev/null | tail -n +1 || true
kubectl get pods -n network-operator 2>/dev/null | tail -n +1 || true
kubectl get pods -n sriov-network-operator 2>/dev/null | tail -n +1 || true
kubectl get pods -n "$NS" 2>/dev/null | tail -n +1 || true

sec "Advertised resources (GPU + RDMA)"
kubectl get nodes -o custom-columns=\
'NODE:.metadata.name,GPU:.status.allocatable.nvidia\.com/gpu,RDMA:.status.allocatable.rdma/rdma_shared_devices_a' \
  2>/dev/null || true

sec "Node health labels (self-healing)"
kubectl get nodes -L infra-act.io/roce-state 2>/dev/null || true

sec "Node RoCE/RDMA/GPU conditions"
kubectl get nodes -o json 2>/dev/null | \
  python3 -c '
import sys, json
data = json.load(sys.stdin)
for n in data.get("items", []):
    name = n["metadata"]["name"]
    conds = {c["type"]: c["status"] for c in n.get("status", {}).get("conditions", [])
             if c["type"] in ("RoCEHealthy","RDMADeviceHealthy","GPUHealthy")}
    if conds:
        print(f"  {name}: {conds}")
' 2>/dev/null || echo "  (health probe not reporting yet)"

sec "NetworkAttachmentDefinition (Multus)"
kubectl get net-attach-def -n "$NS" 2>/dev/null || \
  echo "  none found — check SriovNetwork/roce-sriov-net"

sec "RoCE tuning DaemonSet"
kubectl get ds -n "$NS" roce-tune 2>/dev/null || echo "  roce-tune not installed"
echo
echo "To run the NCCL all-reduce test (after pods are Ready):"
echo "  kubectl apply -f manifests/02-workloads/nccl-test-job.yaml"
echo "  kubectl -n $NS exec -it nccl-test-0 -- bash -lc 'all_reduce_perf -b 8 -e 8G -f 2 -g 8'"
echo
echo "Healthy signature: near line-rate busbw, ECN/CNP counters rising, PFC pauses ~0."
