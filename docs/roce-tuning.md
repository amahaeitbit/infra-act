# RoCEv2 Lossless Fabric Tuning — PFC · ECN · DCQCN

This is the heart of `infra-act`. RoCEv2 runs RDMA over UDP/IP and is highly sensitive
to packet loss. We make the fabric **lossless** (PFC), **congestion-aware** (ECN), and
**self-regulating** (DCQCN). All three must agree on the **same traffic class** end to
end — host NIC *and* every switch hop.

## 0. The class mapping (must match everywhere)

| Knob | Value | Notes |
|------|-------|-------|
| RoCE traffic class (DSCP) | **26** | DSCP 26 → IP ToS `0x68` (`26 << 2`) |
| Priority / PCP (L2) | **3** | 802.1p priority used for PFC |
| Switch CoS / queue | **3** | the lossless queue |
| CNP DSCP | **48** (priority 6) | CNPs ride a separate, high-priority class |
| MTU | **9000** (jumbo) | consistent across NIC + fabric |

> DSCP-based PFC is preferred over PCP for L3 (routed) RoCE. ConnectX maps DSCP→prio
> internally; we set `trust dscp`.

---

## 1. PFC — Priority Flow Control (IEEE 802.1Qbb)

PFC sends per-priority PAUSE frames so a congested receiver never has to drop packets
on the RoCE priority. We enable PFC **only on priority 3**.

### Host NIC (ConnectX) — applied by the RoCE DaemonSet

```bash
# Enable PFC on priority 3 only (prio bitmask: 0,0,0,1,0,0,0,0)
mlnx_qos -i <iface> --pfc 0,0,0,1,0,0,0,0

# Trust DSCP so the NIC honors DSCP→priority mapping
mlnx_qos -i <iface> --trust dscp

# Map DSCP 26 -> priority 3 (the RoCE class)
mlnx_qos -i <iface> --dscp2prio set,26,3

# Optional: bandwidth allocation per Traffic Class (ETS), give RoCE 50%
mlnx_qos -i <iface> --tsa=ets,ets,ets,ets,ets,ets,ets,ets \
                    --tcbw=10,10,10,50,5,5,5,5
```

### Switch side (NVIDIA Cumulus / generic DCB example)

```
# Trust DSCP, map DSCP 26 to switch-priority 3, make CoS3 lossless with PFC
interface swp1-32
  qos trust dscp
  qos remark dscp-to-switch-priority 26 3
  pfc priority 3
  pfc buffer headroom 9000
```

Verify PFC is negotiated and counting pauses (not zero only on congestion):

```bash
mlnx_qos -i <iface>                                  # shows enabled prio
ethtool -S <iface> | grep -i pause                   # rx/tx pause frames
cat /sys/class/net/<iface>/qos/...                   # per-prio counters
```

---

## 2. ECN — Explicit Congestion Notification

Instead of dropping when a queue builds, switches **mark** the ECN bits (WRED/RED).
The receiving NIC converts marks into **CNPs** sent back to the sender.

### Host NIC — enable ECN for RoCE (np = notification point, rp = reaction point)

```bash
# Enable ECN marking handling on the RoCE traffic class (per mlx5 device)
echo 1 > /sys/class/net/<iface>/ecn/roce_np/enable/3   # notification point, prio 3
echo 1 > /sys/class/net/<iface>/ecn/roce_rp/enable/3   # reaction point,     prio 3

# CNP DSCP / prio (send CNPs on prio 6 / DSCP 48)
echo 48 > /sys/class/net/<iface>/ecn/roce_np/cnp_dscp
echo 6  > /sys/class/net/<iface>/ecn/roce_np/cnp_802p_prio
```

### Switch side — WRED + ECN marking on the lossless queue (CoS3)

```
# Start marking at 150KB, mark all by 1.5MB (tune to buffer/port speed)
interface swp1-32
  qos wred-ecn cos 3 min-threshold 150000 max-threshold 1500000 \
      probability 100 ecn-only
```

Goal: ECN should kick in **before** PFC. PFC is the safety net; ECN+DCQCN do the
day-to-day work so we avoid PFC storms and head-of-line blocking.

---

## 3. DCQCN — Data Center Quantized Congestion Notification

DCQCN is the ConnectX rate-control algorithm. The **reaction point (RP)** cuts the
sending rate on CNP receipt, then additively recovers. The **notification point (NP)**
governs CNP generation. Parameters live under `/sys/class/net/<iface>/ecn/roce_rp/`
and `.../roce_np/` (and on some stacks via `mlxreg`/`mstconfig`).

### Key DCQCN parameters (reaction point) and `infra-act` defaults

| Parameter | sysfs (under `ecn/roce_rp/`) | Default | Meaning |
|-----------|------------------------------|---------|---------|
| Alpha update interval | `dce_tcp_g` / `rpg_*` | tuned | EWMA gain for rate decrease |
| Rate reduce on CNP | `rate_reduce_monitor_period` | 4 (µs) | min period between cuts |
| Rate to set first CNP | `rpg_time_reset` | 300 | recovery timer |
| Min decrement factor | `clamp_tgt_rate` | 1 | clamp target on CNP |
| Initial AI rate | `rpg_ai_rate` | 5 (Mbps step) | additive-increase step |
| Hai rate | `rpg_hai_rate` | 50 | hyper-increase step |
| Byte reset | `rpg_byte_reset` | 32767 | bytes before stage change |
| Threshold | `rpg_threshold` | 5 | stages before hyper-increase |

### Notification point (CNP generation)

| Parameter | sysfs (under `ecn/roce_np/`) | Default | Meaning |
|-----------|------------------------------|---------|---------|
| CNP min interval | `min_time_between_cnps` | 4 (µs) | rate-limit CNPs |
| CNP DSCP | `cnp_dscp` | 48 | CNP traffic class |
| CNP 802.1p | `cnp_802p_prio` | 6 | CNP L2 priority |

The DaemonSet writes these from `values.yaml` so they are fully overridable. Example:

```bash
# Reaction point tuning (applied per device, per prio 3)
echo 1   > /sys/class/net/<iface>/ecn/roce_rp/enable/3
echo 5   > /sys/class/net/<iface>/ecn/roce_rp/rpg_ai_rate
echo 50  > /sys/class/net/<iface>/ecn/roce_rp/rpg_hai_rate
echo 300 > /sys/class/net/<iface>/ecn/roce_rp/rpg_time_reset

# Notification point tuning
echo 4   > /sys/class/net/<iface>/ecn/roce_np/min_time_between_cnps
```

### Also set the RoCE ToS for the CMA (used by NCCL/UCX)

```bash
cma_roce_tos -d <ib_dev> -t 104     # ToS 104 = DSCP 26 (26<<2)
cma_roce_mode -d <ib_dev> -p 1 -m 2 # force RoCEv2
```

---

## 4. End-to-end validation

```bash
# 1) Confirm RoCEv2 + ToS
show_gids                                   # v2 GIDs present
cma_roce_mode -d mlx5_0 -p 1                # => RoCE v2

# 2) Bandwidth + that PFC isn't constantly pausing
ib_write_bw -d mlx5_0 --report_gbits -F &   # server
ib_write_bw -d mlx5_0 --report_gbits <ip>   # client (expect near line-rate)

# 3) Watch ECN marks + CNPs climb under load, PFC pauses stay low
cat /sys/class/infiniband/mlx5_0/ports/1/counters/np_ecn_marked_roce_packets
cat /sys/class/infiniband/mlx5_0/ports/1/counters/rp_cnp_handled
ethtool -S <iface> | grep -i pause

# 4) NCCL all-reduce across nodes
NCCL_IB_HCA=mlx5 NCCL_IB_GID_INDEX=3 NCCL_IB_TC=104 \
  all_reduce_perf -b 8 -e 8G -f 2 -g 8
```

**Healthy signature:** ECN-marked + CNP counters rise under load, throughput near
line rate, and PFC pause counters stay near zero (PFC only as a rare safety net).

## 5. How `infra-act` applies this

`roce-config/roce-tune-daemonset.yaml` runs a privileged pod on every RoCE node that
renders these commands from `roce-config/tuning.env` (sourced from Helm `values.yaml`),
making the entire PFC/ECN/DCQCN profile declarative and overridable per cluster.
