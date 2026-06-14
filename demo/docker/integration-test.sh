#!/usr/bin/env bash
# End-to-end integration test for the LIVE docker demo.
# Injects all three fault types across different nodes and verifies the
# detect -> alert (Photon) -> remediate -> recover loop actually fired.
set -uo pipefail
cd "$(dirname "$0")/../.."

COMPOSE="docker compose -f demo/docker/docker-compose.yml"
PHOTON="http://localhost:9099"
FAB="http://localhost:8088"
PASS=0 FAIL=0
ok(){ echo "  [PASS] $1"; PASS=$((PASS+1)); }
no(){ echo "  [FAIL] $1"; FAIL=$((FAIL+1)); }

echo "=== A) services ==="
$COMPOSE ps --format '{{.Service}}: {{.Status}}'
up=$($COMPOSE ps --services --filter status=running | wc -l | tr -d ' ')
[ "$up" = "6" ] && ok "6/6 containers running" || no "only $up/6 containers running"

echo "=== B) baseline heal ==="
bash demo/docker/fault.sh heal >/dev/null 2>&1; sleep 6

echo "=== C) inject 3 fault types ==="
bash demo/docker/fault.sh pfc_storm    gpu-node-01 >/dev/null; sleep 9
bash demo/docker/fault.sh bgp_down     gpu-node-02 >/dev/null; sleep 9
bash demo/docker/fault.sh path_degrade gpu-node-03 >/dev/null; sleep 12

echo "=== D) Photon notifications ==="
MSGS=$(curl -fsS "$PHOTON/api/messages")
echo "$MSGS" | python3 -c "import sys,json;[print('  -',m['severity'].ljust(8),m['title'],'::',m['message']) for m in reversed(json.load(sys.stdin))]"
echo "$MSGS" | grep -q "RoCEHealthy=PFCStorm" && ok "RoCE PFC-storm alert pushed" || no "no RoCE PFC-storm alert"
echo "$MSGS" | grep -q "BGPHealthy=SessionDown" && ok "BGP session-down alert pushed" || no "no BGP alert"
echo "$MSGS" | grep -q "PathHealthy=PathDegraded" && ok "ECMP path-degrade alert pushed" || no "no path alert"
echo "$MSGS" | grep -q "Node recovered" && ok "recovery notice pushed (self-heal worked)" || no "no recovery notice"

echo "=== E) final node conditions (expect all True after heal) ==="
ST=$(curl -fsS "$FAB/state")
echo "$ST" | python3 -c "import sys,json;[print('  ',n,{k:v['status'] for k,v in nd['conditions'].items()}) for n,nd in json.load(sys.stdin)['nodes'].items()]"
BAD=$(echo "$ST" | python3 -c "import sys,json;d=json.load(sys.stdin);print(sum(1 for nd in d['nodes'].values() for v in nd['conditions'].values() if v['status']=='False'))")
[ "$BAD" = "0" ] && ok "all conditions healthy again ($BAD False)" || no "$BAD conditions still False"

echo ""
echo "=== RESULT: $PASS passed, $FAIL failed ==="
[ "$FAIL" = "0" ]
