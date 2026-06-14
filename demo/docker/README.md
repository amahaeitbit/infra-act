# infra-act — LIVE Docker demo

A **real, running** version of the infra-act self-healing loop. Six containers
talk to each other over a Docker network and reproduce the full
detect → alert → remediate → recover cycle — **no Kubernetes, no GPU, no RDMA
hardware required**. You watch alerts arrive live in your browser.

> This is the *live* counterpart to the pure-Python simulations
> (`make run-paths`, `make run-loop`). Those print to your terminal; this runs
> actual containers and a real HTTP notification service.

## Architecture

```
                 ┌──────────────┐
   inject fault  │  fabric-sim  │  cluster + BGP/EVPN fabric state (REST :8080)
   ───────────►  │  (:8088)     │  3 nodes · 2 ECMP paths · BGP/BFD sessions
                 └──────┬───────┘
        ┌───────────────┼────────────────┐
        ▼               ▼                 ▼
   ┌─────────┐    ┌──────────────┐   ┌──────────────┐
   │  probe  │    │ path-monitor │   │ remediation  │
   │ RoCE    │    │ BGP + ECMP   │   │ heals nodes  │
   │ health  │    │ path health  │   │ on cooldown  │
   └────┬────┘    └──────┬───────┘   └──────────────┘
        │ writes node conditions │
        ▼                        ▼
   (RoCEHealthy)        (BGPHealthy / PathHealthy)
        └───────────┬────────────┘
                    ▼
            ┌───────────────┐        ┌────────────────────────────┐
            │  alert-agent  │ ─push─►│  photon-mock (:9099)        │
            │  watch + warn │        │  Photon receiver + live web │
            └───────────────┘        └────────────────────────────┘
```

| Container | Mirrors | Role |
|-----------|---------|------|
| `fabric-sim` | K8s API + FRR/fabric | holds cluster+fabric state; accepts fault injection |
| `probe` | `self-healing/health-probe.sh` | writes `RoCEHealthy` from PFC/bandwidth |
| `path-monitor` | `path-monitor/path-monitor.py` | writes `BGPHealthy`/`PathHealthy` from BGP/BFD + ECMP |
| `remediation` | `self-healing/remediation-controller.py` | heals nodes with unhealthy conditions |
| `alert-agent` | `self-healing/alert-agent.py` | pushes Photon notifications on transitions |
| `photon-mock` | Photon push service | receives alerts + serves the live dashboard |

## Run it

```bash
make demo-live                 # build image + start all 6 containers
# open the live dashboard:
open http://localhost:9099

# inject faults and watch the dashboard react + auto-heal:
make demo-live-fault           # path_degrade (ECMP path loss) on gpu-node-03
make demo-live-fault F=pfc_storm     # RoCE PFC storm (critical)
make demo-live-fault F=bgp_down      # uplink BGP/BFD session down
make demo-live-status          # dump the current fabric/cluster state JSON
make demo-live-logs            # follow all container logs
make demo-live-down            # stop + remove everything
```

### What you'll see

Within a few seconds of injecting a fault:

1. **probe / path-monitor** flips the relevant node condition to `False`.
2. **alert-agent** pushes a Photon notification — it appears live at
   `http://localhost:9099` (🚨 critical for RoCE, ⚠️ warning for path/BGP).
3. **remediation** detects the unhealthy condition and heals the node
   (the live analogue of restart-device-plugin → reapply-tuning → reset-NIC).
4. Conditions return to `True`; alert-agent sends a 🔔 **recovery** notice.

Verified run (`curl localhost:9099/api/messages`):
```
info     | alert agent online        | watching RoCEHealthy, …, BGPHealthy, PathHealthy
warning  | Node unhealthy: gpu-node-03 | PathHealthy=PathDegraded(1/2). Self-healing is remediating.
info     | Node recovered: gpu-node-03 | All conditions healthy again — back in service.
```

## Notes

- The image is built from the **repo root** (`context: ../..`) so it can copy the
  agent scripts; everything is pure Python stdlib (no pip).
- Ports: `9099` (Photon dashboard) and `8088` (fabric API) are published to
  localhost. Change them in `docker-compose.yml` if they conflict.
- This demo intentionally swaps the real Kubernetes API / FRR for `fabric-sim`
  so it runs anywhere Docker does. The production path is the Helm chart in
  `helm/infra-act` (GPU/Network/SR-IOV operators + the same agents as DaemonSets).
