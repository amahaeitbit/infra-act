#!/usr/bin/env bash
# =============================================================================
# RoCE tuning DRY-RUN — builds a fake /sys tree and runs the real tuning logic
# from roce-config/tuning.env, PRINTING every PFC/ECN/DCQCN command instead of
# touching hardware. Lets you see exactly what infra-act would do to a NIC.
# =============================================================================
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
ENV_FILE="$ROOT/roce-config/tuning.env"
IFACE="${1:-mlx5_demo0}"

# shellcheck disable=SC1090
source "$ENV_FILE"

C_G='\033[32m'; C_C='\033[36m'; C_Y='\033[33m'; C_0='\033[0m'
say()  { echo -e "${C_C}$*${C_0}"; }
cmd()  { echo -e "  ${C_G}\$ $*${C_0}"; }
note() { echo -e "  ${C_Y}# $*${C_0}"; }

echo
say "=== infra-act RoCE tuning DRY-RUN on ${IFACE} ==="
note "values sourced from roce-config/tuning.env"
echo

say "[1/4] PFC — IEEE 802.1Qbb (lossless on priority ${ROCE_PRIO})"
if [[ "$PFC_ENABLED" == "true" ]]; then
  cmd "mlnx_qos -i ${IFACE} --trust ${PFC_TRUST}"
  cmd "mlnx_qos -i ${IFACE} --pfc ${PFC_MASK}"
  cmd "mlnx_qos -i ${IFACE} --dscp2prio set,${ROCE_DSCP},${ROCE_PRIO}"
  [[ "$ETS_ENABLED" == "true" ]] && \
    cmd "mlnx_qos -i ${IFACE} --tsa=ets,ets,ets,ets,ets,ets,ets,ets --tcbw=${ETS_TCBW}"
else
  note "PFC disabled"
fi
echo

say "[2/4] ECN — mark instead of drop; generate CNPs on priority ${CNP_PRIO}"
if [[ "$ECN_ENABLED" == "true" ]]; then
  [[ "$ECN_NP_ENABLE" == "true" ]] && cmd "echo 1 > /sys/class/net/${IFACE}/ecn/roce_np/enable/${ROCE_PRIO}"
  [[ "$ECN_RP_ENABLE" == "true" ]] && cmd "echo 1 > /sys/class/net/${IFACE}/ecn/roce_rp/enable/${ROCE_PRIO}"
  cmd "echo ${CNP_DSCP} > /sys/class/net/${IFACE}/ecn/roce_np/cnp_dscp"
  cmd "echo ${CNP_PRIO} > /sys/class/net/${IFACE}/ecn/roce_np/cnp_802p_prio"
else
  note "ECN disabled"
fi
echo

say "[3/4] DCQCN — NIC rate control (reaction + notification point)"
if [[ "$DCQCN_ENABLED" == "true" ]]; then
  cmd "echo ${RPG_AI_RATE}    > /sys/class/net/${IFACE}/ecn/roce_rp/rpg_ai_rate"
  cmd "echo ${RPG_HAI_RATE}   > /sys/class/net/${IFACE}/ecn/roce_rp/rpg_hai_rate"
  cmd "echo ${RPG_TIME_RESET} > /sys/class/net/${IFACE}/ecn/roce_rp/rpg_time_reset"
  cmd "echo ${RPG_BYTE_RESET} > /sys/class/net/${IFACE}/ecn/roce_rp/rpg_byte_reset"
  cmd "echo ${RPG_THRESHOLD}  > /sys/class/net/${IFACE}/ecn/roce_rp/rpg_threshold"
  cmd "echo ${CLAMP_TGT_RATE} > /sys/class/net/${IFACE}/ecn/roce_rp/clamp_tgt_rate"
  cmd "echo ${MIN_TIME_BETWEEN_CNPS} > /sys/class/net/${IFACE}/ecn/roce_np/min_time_between_cnps"
else
  note "DCQCN disabled"
fi
echo

say "[4/4] RoCEv2 mode + ToS + MTU"
cmd "cma_roce_mode -d <ibdev> -p 1 -m 2        # force RoCEv2"
cmd "cma_roce_tos  -d <ibdev> -t ${ROCE_TOS}   # DSCP ${ROCE_DSCP} << 2"
cmd "ip link set dev ${IFACE} mtu ${MTU}"
echo
say "=== dry-run complete — no hardware was touched ==="
note "On a real node, run: sudo ../scripts/apply-roce-tuning.sh ${IFACE}"
echo
