# Switch-side configuration — PFC + ECN/WRED (the other half of lossless RoCE)

> Host tuning alone is NOT enough. The leaf/spine fabric must apply the **same**
> traffic-class mapping, PFC on the RoCE priority, and WRED+ECN marking — or the
> fabric will drop RDMA packets and performance collapses.

The class mapping must match `roce-config/tuning.env`:

| Item | Value |
|------|-------|
| RoCE data DSCP | 26 → switch-priority/CoS 3 |
| CNP DSCP | 48 → switch-priority 6 |
| Lossless queue | CoS 3 (PFC enabled) |
| MTU | 9000 |

---

## NVIDIA Cumulus Linux (NVUE) example

```bash
# 1) Trust DSCP and map DSCP 26 -> switch-priority 3, DSCP 48 -> 6
nv set qos mapping default-global ingress-remark dscp 26 switch-priority 3
nv set qos mapping default-global ingress-remark dscp 48 switch-priority 6

# 2) Enable PFC on switch-priority 3 for all RoCE-facing ports
nv set qos pfc default-global switch-priority 3
nv set interface swp1-32 qos pfc profile default-global

# 3) WRED + ECN marking on the lossless queue (TC3). ECN-only (don't drop).
nv set qos congestion-control default-global traffic-class 3 \
    congestion-control ecn
nv set qos congestion-control default-global traffic-class 3 \
    min-threshold 150000 max-threshold 1500000 probability 100

# 4) ETS — give RoCE TC3 a 50% guaranteed share
nv set qos scheduler default-global traffic-class 3 weight 50

nv config apply
```

## Generic DCB / Broadcom-style CLI (concept)

```
qos trust dscp
qos map dscp 26 to cos 3
qos map dscp 48 to cos 6
priority-flow-control mode on
priority-flow-control priority 3 no-drop
interface ethernet 1/1-1/32
  priority-flow-control priority 3 no-drop
  random-detect ecn
  random-detect cos 3 minimum-threshold 150 maximum-threshold 1500 mark-probability 100
```

---

## Validation from a switch

```bash
# PFC negotiated + pause counters per priority
show pfc counters

# ECN marked packets on TC3 (should rise under load, not packet drops)
show qos congestion-control
show interface counters queue
```

**Target behavior:** under congestion you see ECN marks climb and CNPs flow back,
DCQCN throttles senders, and PFC pause frames stay near zero. PFC should only fire
as a brief safety net — never continuously (that indicates mis-tuned ECN thresholds).
