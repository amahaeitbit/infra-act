#!/usr/bin/env bash
# Inject a fault into the LIVE docker demo (talks to fabric-sim on :8088).
# Usage: fault.sh [pfc_storm|path_degrade|bgp_down] [node]   |   fault.sh heal
set -euo pipefail
FAB="${FABRIC_URL:-http://localhost:8088}"
ACT="${1:-path_degrade}"
NODE="${2:-gpu-node-03}"

post() { curl -fsS -X POST "$FAB$1" -H 'Content-Type: application/json' -d "$2" >/dev/null; }

case "$ACT" in
  heal)
    post /heal '{}'
    echo "✓ cleared all injected faults"
    ;;
  pfc_storm|path_degrade|bgp_down)
    post /inject "{\"type\":\"$ACT\",\"node\":\"$NODE\"}"
    echo "✓ injected '$ACT' on $NODE"
    echo "  → watch http://localhost:9099 for the Photon alert + auto-heal"
    ;;
  status)
    curl -fsS "$FAB/state" | python3 -m json.tool
    ;;
  *)
    echo "usage: $0 [pfc_storm|path_degrade|bgp_down|heal|status] [node]" >&2
    exit 2
    ;;
esac
