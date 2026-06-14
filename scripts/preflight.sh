#!/usr/bin/env bash
# =============================================================================
# infra-act preflight — verify the cluster + hardware are ready before install.
# Safe, read-only checks. Exits non-zero if a hard requirement is missing.
# =============================================================================
set -uo pipefail

PASS=0; WARN=0; FAIL=0
ok()   { echo "  [ OK ] $*"; PASS=$((PASS+1)); }
warn() { echo "  [WARN] $*"; WARN=$((WARN+1)); }
bad()  { echo "  [FAIL] $*"; FAIL=$((FAIL+1)); }
sec()  { echo; echo "== $* =="; }

sec "Tooling"
for t in kubectl helm; do
  if command -v "$t" >/dev/null 2>&1; then ok "$t present ($($t version --short 2>/dev/null | head -1))"
  else bad "$t not found in PATH"; fi
done

sec "Cluster reachability"
if kubectl cluster-info >/dev/null 2>&1; then
  ok "cluster reachable"
  kver=$(kubectl version -o json 2>/dev/null | grep -o '"gitVersion":"[^"]*"' | head -1)
  ok "server $kver"
else
  bad "cannot reach cluster (kubectl cluster-info failed)"
fi

sec "GPU nodes"
gpu_nodes=$(kubectl get nodes -o jsonpath='{range .items[*]}{.metadata.name}{" "}{.status.allocatable.nvidia\.com/gpu}{"\n"}{end}' 2>/dev/null | awk '$2>0{print $1}')
if [[ -n "$gpu_nodes" ]]; then ok "GPU-allocatable nodes: $(echo "$gpu_nodes" | wc -l | tr -d ' ')"
else warn "no nodes advertise nvidia.com/gpu yet (GPU Operator not installed?)"; fi

sec "RDMA resource"
rdma=$(kubectl get nodes -o jsonpath='{range .items[*]}{.status.allocatable}{"\n"}{end}' 2>/dev/null | grep -c 'rdma/' || true)
if [[ "${rdma:-0}" -gt 0 ]]; then ok "rdma/* resource advertised on $rdma node(s)"
else warn "no rdma/* resource yet (Network/SR-IOV operator not installed?)"; fi

sec "Mellanox/NVIDIA NIC presence (NFD label)"
mlx=$(kubectl get nodes -l feature.node.kubernetes.io/pci-15b3.present=true --no-headers 2>/dev/null | wc -l | tr -d ' ')
if [[ "${mlx:-0}" -gt 0 ]]; then ok "ConnectX (15b3) detected on $mlx node(s)"
else warn "no nodes labeled pci-15b3.present=true (install NFD / SR-IOV operator)"; fi

sec "CNI plugins (Multus)"
if kubectl get daemonset -A 2>/dev/null | grep -qi multus; then ok "Multus DaemonSet present"
else warn "Multus not found — apply manifests/01-network/multus-whereabouts.md"; fi

sec "Summary"
echo "  PASS=$PASS  WARN=$WARN  FAIL=$FAIL"
if [[ "$FAIL" -gt 0 ]]; then
  echo "Preflight FAILED — resolve [FAIL] items before installing."; exit 1
fi
echo "Preflight OK (warnings are non-blocking)."
