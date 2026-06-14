#!/usr/bin/env bash
# =============================================================================
# infra-act demo driver
# =============================================================================
# A hardware-free, end-to-end demo of the infra-act self-healing control loop on
# a local kind cluster. See ./README.md.
#
#   ./demo.sh up          create kind cluster + simulate RoCE/GPU nodes
#   ./demo.sh deploy       deploy the real remediation controller (sim mode)
#   ./demo.sh watch        live view of nodes/conditions/pods
#   ./demo.sh fault <w>    inject "PFC storm" on a worker (RoCEHealthy=False)
#   ./demo.sh heal  <w>    clear the fault (RoCEHealthy=True)
#   ./demo.sh roce-dryrun  print the PFC/ECN/DCQCN commands (no hardware)
#   ./demo.sh tour         run the whole scripted demo automatically
#   ./demo.sh down         delete the kind cluster
# =============================================================================
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
CLUSTER="infra-act-demo"
KCTX="kind-${CLUSTER}"
KUBECTL=(kubectl --context "$KCTX")

C_B='\033[34m'; C_G='\033[32m'; C_Y='\033[33m'; C_R='\033[31m'; C_0='\033[0m'
info() { echo -e "${C_B}==>${C_0} $*"; }
ok()   { echo -e "${C_G}[ok]${C_0} $*"; }
warn() { echo -e "${C_Y}[!]${C_0} $*"; }
err()  { echo -e "${C_R}[x]${C_0} $*" >&2; }

need() { command -v "$1" >/dev/null 2>&1 || { err "missing tool: $1"; MISSING=1; }; }

check_tools() {
  MISSING=0
  need docker; need kind; need kubectl
  if [[ "$MISSING" == "1" ]]; then
    err "Install the missing tools. On macOS: brew install kind kubectl docker"
    exit 1
  fi
}

# Pick the worker node names (first/second non-control-plane node).
worker_node() {
  local which="${1:-worker}"
  local nodes
  nodes=$("${KUBECTL[@]}" get nodes --no-headers -o custom-columns=NAME:.metadata.name 2>/dev/null \
          | grep -v control-plane)
  case "$which" in
    worker|worker1|1) echo "$nodes" | sed -n '1p' ;;
    worker2|2)        echo "$nodes" | sed -n '2p' ;;
    *)                echo "$which" ;;  # treat as explicit node name
  esac
}

cmd_up() {
  check_tools
  info "Creating kind cluster '${CLUSTER}' (1 control-plane + 2 workers)..."
  if kind get clusters 2>/dev/null | grep -qx "$CLUSTER"; then
    warn "cluster already exists; reusing"
  else
    kind create cluster --config "$HERE/kind-cluster.yaml" || { err "kind create failed"; exit 1; }
  fi

  info "Labeling workers as simulated RoCE/GPU nodes..."
  for w in $("${KUBECTL[@]}" get nodes --no-headers -o custom-columns=NAME:.metadata.name | grep -v control-plane); do
    "${KUBECTL[@]}" label node "$w" \
      feature.node.kubernetes.io/pci-15b3.present=true \
      nvidia.com/gpu.present=true \
      infra-act.io/roce-state=healthy --overwrite >/dev/null
    ok "labeled $w"
  done

  info "Creating infra-act namespace + a simulated NetworkAttachmentDefinition..."
  "${KUBECTL[@]}" apply -f "$HERE/k8s/rbac.yaml" >/dev/null
  cat <<'EOF' | "${KUBECTL[@]}" apply -f - >/dev/null
apiVersion: apiextensions.k8s.io/v1
kind: CustomResourceDefinition
metadata:
  name: network-attachment-definitions.k8s.cni.cncf.io
spec:
  group: k8s.cni.cncf.io
  scope: Namespaced
  names:
    plural: network-attachment-definitions
    singular: network-attachment-definition
    kind: NetworkAttachmentDefinition
    shortNames: ["net-attach-def"]
  versions:
    - name: v1
      served: true
      storage: true
      schema:
        openAPIV3Schema:
          type: object
          x-kubernetes-preserve-unknown-fields: true
EOF
  cat <<'EOF' | "${KUBECTL[@]}" apply -f - >/dev/null
apiVersion: k8s.cni.cncf.io/v1
kind: NetworkAttachmentDefinition
metadata:
  name: roce-sriov-net
  namespace: infra-act
spec:
  config: |
    {
      "cniVersion": "0.3.1",
      "type": "sriov",
      "vlanQoS": 3,
      "ipam": { "type": "whereabouts", "range": "192.168.50.0/24" }
    }
EOF
  ok "simulated RoCE network 'roce-sriov-net' created"
  echo
  ok "Cluster ready. Next: ./demo.sh deploy"
}

cmd_deploy() {
  info "Packaging the REAL remediation-controller.py into a ConfigMap..."
  "${KUBECTL[@]}" -n infra-act create configmap infra-act-controller-code \
    --from-file=remediation-controller.py="$ROOT/self-healing/remediation-controller.py" \
    --dry-run=client -o yaml | "${KUBECTL[@]}" apply -f - >/dev/null
  ok "controller code mounted"

  info "Deploying the remediation controller (simulation mode)..."
  "${KUBECTL[@]}" apply -f "$HERE/k8s/controller.yaml" >/dev/null
  "${KUBECTL[@]}" -n infra-act rollout status deploy/infra-act-remediation-controller --timeout=120s || true
  ok "controller running"
  echo
  info "In simulation mode the health probe is replaced by manual fault injection."
  ok  "Try:  ./demo.sh watch   (terminal 2)   then   ./demo.sh fault worker"
}

cmd_watch() {
  info "Watching nodes (schedulable + roce-state) and controller logs. Ctrl-C to stop."
  echo
  while true; do
    clear
    echo "== infra-act demo — $(date -u +%T) UTC =="
    echo
    echo "NODES:"
    "${KUBECTL[@]}" get nodes \
      -L infra-act.io/roce-state -L infra-act.io/fence \
      -o wide 2>/dev/null | awk '{printf "  %s\n", $0}'
    echo
    echo "NODE CONDITIONS (RoCE/RDMA/GPU):"
    "${KUBECTL[@]}" get nodes -o json 2>/dev/null | python3 - <<'PY'
import sys, json
d = json.load(sys.stdin)
for n in d.get("items", []):
    name = n["metadata"]["name"]
    cs = {c["type"]: c["status"] for c in n.get("status",{}).get("conditions",[])
          if c["type"] in ("RoCEHealthy","RDMADeviceHealthy","GPUHealthy")}
    sched = "SchedulingDisabled" if n.get("spec",{}).get("unschedulable") else "Ready"
    if cs:
        print(f"  {name:28} {sched:20} {cs}")
PY
    echo
    echo "RECENT CONTROLLER LOG:"
    "${KUBECTL[@]}" -n infra-act logs deploy/infra-act-remediation-controller --tail=8 2>/dev/null \
      | sed 's/^/  /'
    sleep 2
  done
}

# Inject/clear a node condition via kubectl patch on /status.
set_condition() {
  local node="$1" status="$2" reason="$3" msg="$4"
  local now; now=$(date -u +%Y-%m-%dT%H:%M:%SZ)
  "${KUBECTL[@]}" patch node "$node" --subresource=status --type=merge -p \
"{\"status\":{\"conditions\":[{\"type\":\"RoCEHealthy\",\"status\":\"$status\",\"reason\":\"$reason\",\"message\":\"$msg\",\"lastHeartbeatTime\":\"$now\",\"lastTransitionTime\":\"$now\"}]}}" \
    >/dev/null 2>&1 \
  || "${KUBECTL[@]}" patch node "$node" --type=merge --subresource=status -p \
"{\"status\":{\"conditions\":[{\"type\":\"RoCEHealthy\",\"status\":\"$status\",\"reason\":\"$reason\",\"message\":\"$msg\",\"lastHeartbeatTime\":\"$now\",\"lastTransitionTime\":\"$now\"}]}}" \
    >/dev/null
}

cmd_fault() {
  local node; node=$(worker_node "${1:-worker}")
  [[ -n "$node" ]] || { err "could not resolve worker node"; exit 1; }
  warn "Injecting PFC storm fault on ${node} (RoCEHealthy=False)..."
  set_condition "$node" "False" "PFCStorm" "simulated: pause frames > threshold on prio 3"
  "${KUBECTL[@]}" label node "$node" infra-act.io/roce-state=failed --overwrite >/dev/null
  ok "fault injected on ${node}. Watch the controller cordon/drain it within ~${C_Y}cooldown${C_0}s."
}

cmd_heal() {
  local node; node=$(worker_node "${1:-worker}")
  [[ -n "$node" ]] || { err "could not resolve worker node"; exit 1; }
  info "Clearing fault on ${node} (RoCEHealthy=True)..."
  set_condition "$node" "True" "OK" "simulated: links up, PFC nominal"
  "${KUBECTL[@]}" label node "$node" infra-act.io/roce-state=healthy --overwrite >/dev/null
  ok "fault cleared. The controller will auto-uncordon ${node}."
}

cmd_roce_dryrun() {
  bash "$HERE/roce-dryrun.sh" "${1:-mlx5_demo0}"
}

cmd_tour() {
  cmd_up
  echo; info "Pausing 3s..."; sleep 3
  cmd_deploy
  echo; info "Showing the RoCE PFC/ECN/DCQCN tuning that would be applied:"; echo
  cmd_roce_dryrun
  echo; info "Now injecting a fault and watching self-healing for ~30s..."
  local node; node=$(worker_node worker)
  cmd_fault worker
  for i in $(seq 1 15); do
    sleep 2
    local sched; sched=$("${KUBECTL[@]}" get node "$node" -o jsonpath='{.spec.unschedulable}' 2>/dev/null)
    echo "  t=$((i*2))s  ${node} unschedulable=${sched:-false}"
    [[ "$sched" == "true" ]] && { ok "controller cordoned ${node} — self-healing works!"; break; }
  done
  echo; info "Healing the node..."
  cmd_heal worker
  sleep 8
  local sched; sched=$("${KUBECTL[@]}" get node "$node" -o jsonpath='{.spec.unschedulable}' 2>/dev/null)
  if [[ "$sched" != "true" ]]; then ok "${node} auto-uncordoned — recovery works!"; else warn "still cordoned; give it a few more seconds"; fi
  echo; ok "Tour complete. Explore with ./demo.sh watch, or ./demo.sh down to clean up."
}

cmd_down() {
  info "Deleting kind cluster '${CLUSTER}'..."
  kind delete cluster --name "$CLUSTER" || true
  ok "done"
}

usage() {
  sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'
}

case "${1:-}" in
  up)          cmd_up ;;
  deploy)      cmd_deploy ;;
  watch)       cmd_watch ;;
  fault)       cmd_fault "${2:-worker}" ;;
  heal)        cmd_heal "${2:-worker}" ;;
  roce-dryrun) cmd_roce_dryrun "${2:-mlx5_demo0}" ;;
  tour)        cmd_tour ;;
  down)        cmd_down ;;
  ""|-h|--help|help) usage ;;
  *) err "unknown command: $1"; usage; exit 1 ;;
esac
