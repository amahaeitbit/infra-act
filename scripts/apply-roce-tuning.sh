#!/usr/bin/env bash
# =============================================================================
# Standalone RoCE tuner — applies PFC/ECN/DCQCN from roce-config/tuning.env to
# the local host's ConnectX NICs. Run directly on a node (root) for testing,
# or use the in-cluster roce-tune DaemonSet for production.
#
#   sudo ./scripts/apply-roce-tuning.sh [iface ...]
# =============================================================================
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${ROCE_ENV:-$HERE/roce-config/tuning.env}"
[[ -f "$ENV_FILE" ]] || { echo "missing $ENV_FILE"; exit 1; }
# shellcheck disable=SC1090
source "$ENV_FILE"

log() { echo "[roce-tune $(date -u +%T)] $*"; }

detect_ifaces() {
  for d in /sys/class/net/*; do
    n=$(basename "$d")
    if [[ -e "$d/device/driver" ]] && readlink "$d/device/driver" 2>/dev/null | grep -q mlx5; then
      echo "$n"
    fi
  done
}

ibdev_for() { ls "/sys/class/net/$1/device/infiniband" 2>/dev/null | head -n1; }

apply_pfc() {
  local i=$1
  [[ "$PFC_ENABLED" == "true" ]] || return
  log "PFC $i mask=$PFC_MASK trust=$PFC_TRUST"
  mlnx_qos -i "$i" --trust "$PFC_TRUST" || true
  mlnx_qos -i "$i" --pfc "$PFC_MASK" || true
  mlnx_qos -i "$i" --dscp2prio set,"$ROCE_DSCP","$ROCE_PRIO" || true
  [[ "$ETS_ENABLED" == "true" ]] && \
    mlnx_qos -i "$i" --tsa=ets,ets,ets,ets,ets,ets,ets,ets --tcbw="$ETS_TCBW" || true
}

apply_ecn() {
  local i=$1 base="/sys/class/net/$1/ecn"
  [[ "$ECN_ENABLED" == "true" && -d "$base" ]] || return
  [[ "$ECN_NP_ENABLE" == "true" ]] && echo 1 > "$base/roce_np/enable/$ROCE_PRIO" 2>/dev/null || true
  [[ "$ECN_RP_ENABLE" == "true" ]] && echo 1 > "$base/roce_rp/enable/$ROCE_PRIO" 2>/dev/null || true
  echo "$CNP_DSCP" > "$base/roce_np/cnp_dscp" 2>/dev/null || true
  echo "$CNP_PRIO" > "$base/roce_np/cnp_802p_prio" 2>/dev/null || true
  log "ECN $i np=$ECN_NP_ENABLE rp=$ECN_RP_ENABLE cnp_dscp=$CNP_DSCP"
}

apply_dcqcn() {
  local i=$1 rp="/sys/class/net/$1/ecn/roce_rp" np="/sys/class/net/$1/ecn/roce_np"
  [[ "$DCQCN_ENABLED" == "true" && -d "$rp" ]] || return
  echo "$RPG_AI_RATE"   > "$rp/rpg_ai_rate"    2>/dev/null || true
  echo "$RPG_HAI_RATE"  > "$rp/rpg_hai_rate"   2>/dev/null || true
  echo "$RPG_TIME_RESET" > "$rp/rpg_time_reset" 2>/dev/null || true
  echo "$RPG_BYTE_RESET" > "$rp/rpg_byte_reset" 2>/dev/null || true
  echo "$RPG_THRESHOLD" > "$rp/rpg_threshold"  2>/dev/null || true
  echo "$CLAMP_TGT_RATE" > "$rp/clamp_tgt_rate" 2>/dev/null || true
  echo "$MIN_TIME_BETWEEN_CNPS" > "$np/min_time_between_cnps" 2>/dev/null || true
  log "DCQCN $i ai=$RPG_AI_RATE hai=$RPG_HAI_RATE reset=$RPG_TIME_RESET"
}

apply_mode() {
  local i=$1 ibdev; ibdev=$(ibdev_for "$i") || true
  [[ -n "${ibdev:-}" ]] || return
  cma_roce_mode -d "$ibdev" -p 1 -m 2 >/dev/null 2>&1 || true
  cma_roce_tos  -d "$ibdev" -t "$ROCE_TOS" >/dev/null 2>&1 || true
  ip link set dev "$i" mtu "$MTU" 2>/dev/null || true
  log "RoCEv2 ToS=$ROCE_TOS MTU=$MTU on $i ($ibdev)"
}

IFACES=("$@")
[[ ${#IFACES[@]} -gt 0 ]] || mapfile -t IFACES < <(detect_ifaces)
[[ ${#IFACES[@]} -gt 0 ]] || { log "no mlx5 ifaces found"; exit 0; }

for i in "${IFACES[@]}"; do
  log "=== tuning $i ==="
  apply_pfc "$i"; apply_ecn "$i"; apply_dcqcn "$i"; apply_mode "$i"
done
log "done"
