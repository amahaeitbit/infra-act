#!/usr/bin/env bash
# =============================================================================
# infra-act health probe — runs on each RoCE/GPU node, measures fabric + GPU
# health, and writes results as Kubernetes node conditions + a label.
# The remediation controller reacts to these conditions.
# =============================================================================
set -uo pipefail

NODE_NAME="${NODE_NAME:-$(hostname)}"
PROBE_INTERVAL="${PROBE_INTERVAL:-30}"
PFC_PAUSE_PER_SEC_MAX="${PFC_PAUSE_PER_SEC_MAX:-1000}"
ECN_MARKED_RATIO_MAX="${ECN_MARKED_RATIO_MAX:-0.30}"
MIN_BW_GBPS="${MIN_BW_GBPS:-50}"

API="https://kubernetes.default.svc"
TOKEN_FILE=/var/run/secrets/kubernetes.io/serviceaccount/token
CACERT=/var/run/secrets/kubernetes.io/serviceaccount/ca.crt

log() { echo "[health-probe $(date -u +%T)] $*"; }

# Patch a node condition via the Kubernetes API.
set_condition() {
  local ctype="$1" status="$2" reason="$3" msg="$4"
  [[ -f "$TOKEN_FILE" ]] || { log "no SA token; would set $ctype=$status ($reason)"; return; }
  local token; token=$(cat "$TOKEN_FILE")
  local now; now=$(date -u +%Y-%m-%dT%H:%M:%SZ)
  curl -sS --cacert "$CACERT" \
    -H "Authorization: Bearer $token" \
    -H "Content-Type: application/strategic-merge-patch+json" \
    -X PATCH "$API/api/v1/nodes/$NODE_NAME/status" \
    -d "{\"status\":{\"conditions\":[{\"type\":\"$ctype\",\"status\":\"$status\",\"reason\":\"$reason\",\"message\":\"$msg\",\"lastHeartbeatTime\":\"$now\",\"lastTransitionTime\":\"$now\"}]}}" \
    >/dev/null || log "failed to patch condition $ctype"
}

set_label() {
  local key="$1" val="$2"
  [[ -f "$TOKEN_FILE" ]] || return
  local token; token=$(cat "$TOKEN_FILE")
  curl -sS --cacert "$CACERT" \
    -H "Authorization: Bearer $token" \
    -H "Content-Type: application/strategic-merge-patch+json" \
    -X PATCH "$API/api/v1/nodes/$NODE_NAME" \
    -d "{\"metadata\":{\"labels\":{\"$key\":\"$val\"}}}" >/dev/null || true
}

mlx_ifaces() {
  for d in /sys/class/net/*; do
    n=$(basename "$d")
    if [[ -e "$d/device/driver" ]] && readlink "$d/device/driver" 2>/dev/null | grep -q mlx5; then
      echo "$n"
    fi
  done
}

# --- per-iface PFC pause delta ---
read_pause() {
  local i="$1"
  ethtool -S "$i" 2>/dev/null | awk '/tx_pause|rx_pause|pause_ctrl/ {s+=$2} END{print s+0}'
}

# --- ECN-marked counter via IB counters ---
read_ecn_marked() {
  cat /sys/class/infiniband/*/ports/*/counters/np_ecn_marked_roce_packets 2>/dev/null \
    | awk '{s+=$1} END{print s+0}'
}
read_rdma_pkts() {
  cat /sys/class/infiniband/*/ports/*/counters/port_rcv_packets 2>/dev/null \
    | awk '{s+=$1} END{print s+0}'
}

check_roce() {
  local reason="OK" status="True" bad=0
  local ifaces; ifaces=$(mlx_ifaces)
  [[ -n "$ifaces" ]] || { set_condition RoCEHealthy False NoRoCEDevice "no mlx5 netdev"; echo failed; return; }

  for i in $ifaces; do
    # link up?
    local op; op=$(cat "/sys/class/net/$i/operstate" 2>/dev/null || echo down)
    if [[ "$op" != "up" ]]; then reason="LinkDown:$i"; bad=1; break; fi

    # PFC pause rate
    local p1 p2 rate
    p1=$(read_pause "$i"); sleep 1; p2=$(read_pause "$i")
    rate=$(( p2 - p1 ))
    if (( rate > PFC_PAUSE_PER_SEC_MAX )); then reason="PFCStorm:$i:${rate}pps"; bad=1; break; fi
  done

  if (( bad )); then
    status=False
    set_condition RoCEHealthy False "${reason%%:*}" "$reason"
    echo degraded
  else
    set_condition RoCEHealthy True OK "links up, PFC nominal"
    echo healthy
  fi
}

check_rdma_device() {
  if ls /sys/class/infiniband/*/ports/*/state >/dev/null 2>&1 && \
     grep -qi ACTIVE /sys/class/infiniband/*/ports/*/state 2>/dev/null; then
    set_condition RDMADeviceHealthy True OK "IB port ACTIVE"
    echo healthy
  else
    set_condition RDMADeviceHealthy False PortNotActive "no ACTIVE IB port"
    echo failed
  fi
}

check_gpu() {
  if command -v dcgmi >/dev/null 2>&1; then
    if dcgmi health -c 2>/dev/null | grep -qi "Healthy"; then
      set_condition GPUHealthy True OK "DCGM healthy"; echo healthy; return
    else
      set_condition GPUHealthy False DCGMUnhealthy "DCGM reports a problem"; echo degraded; return
    fi
  elif command -v nvidia-smi >/dev/null 2>&1; then
    if nvidia-smi >/dev/null 2>&1; then
      set_condition GPUHealthy True OK "nvidia-smi ok"; echo healthy; return
    fi
  fi
  set_condition GPUHealthy False NoGPUTooling "no dcgmi/nvidia-smi"; echo degraded
}

main_loop() {
  log "probe start on $NODE_NAME (interval=${PROBE_INTERVAL}s)"
  while true; do
    roce=$(check_roce)
    rdma=$(check_rdma_device)
    gpu=$(check_gpu)

    state=healthy
    [[ "$roce" == degraded || "$rdma" == degraded || "$gpu" == degraded ]] && state=degraded
    [[ "$roce" == failed   || "$rdma" == failed   || "$gpu" == failed   ]] && state=failed
    set_label "infra-act.io/roce-state" "$state"

    log "roce=$roce rdma=$rdma gpu=$gpu => $state"
    sleep "$PROBE_INTERVAL"
  done
}

main_loop
