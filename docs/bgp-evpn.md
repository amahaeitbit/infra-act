# BGP EVPN Fabric + Path Monitoring

A high-radix RoCE/GPU cluster needs a **scale-out IP fabric**: a leaf-spine
topology running **eBGP** in the underlay for ECMP load-balancing, and **EVPN
(BGP L2VPN/EVPN, RFC 7432/8365)** as the overlay control plane for VXLAN. This
keeps RoCEv2 traffic loss-free *and* horizontally scalable, and gives multiple
equal-cost paths between any two GPUs.

> Why this matters for infra-act: RDMA is path-sensitive. ECMP spreads flows
> across spines; if a link or path silently degrades, RDMA throughput collapses
> even though the node looks "up". **Path monitoring** (BFD + per-path probes)
> detects this and feeds the same self-healing + Photon alert loop.

---

## 1. Topology

```
                ┌─────────┐     ┌─────────┐
                │ spine-1 │     │ spine-2 │     (BGP AS 65000)
                └────┬────┘     └────┬────┘
          ┌──────────┼───────────────┼──────────┐
          │          │               │          │
     ┌────┴───┐  ┌───┴────┐     ┌────┴───┐  ┌───┴────┐
     │ leaf-1 │  │ leaf-2 │ ... │ leaf-N │  │ ...    │  (AS 65001..6500N)
     └────┬───┘  └───┬────┘     └────────┘  └────────┘
          │          │
      gpu-node-01  gpu-node-02   (ConnectX, dual-homed, ECMP)
```

- **Underlay:** eBGP, unique ASN per leaf, shared ASN per spine pair. Unnumbered
  BGP (BGP-over-link-local) keeps config minimal.
- **Overlay:** EVPN Type-2 (MAC/IP) + Type-3 (IMET) routes distribute reachability
  for the VXLAN VNIs carrying tenant/RoCE networks.
- **ECMP:** GPU nodes are dual-homed; flows hash across both uplinks and all spines.
- **Lossless:** PFC/ECN/DCQCN (see `roce-tuning.md`) still apply per-hop on CoS 3.

---

## 2. Leaf switch — FRR / Cumulus (NVUE) example

```bash
# --- Underlay eBGP (unnumbered) + ECMP ---
nv set router bgp autonomous-system 65001
nv set router bgp router-id 10.0.0.1
nv set vrf default router bgp neighbor swp51 remote-as external   # to spine-1
nv set vrf default router bgp neighbor swp52 remote-as external   # to spine-2
nv set vrf default router bgp address-family ipv4-unicast maximum-paths ecmp 64
nv set vrf default router bgp address-family ipv4-unicast redistribute connected

# --- EVPN overlay ---
nv set vrf default router bgp address-family l2vpn-evpn enable on
nv set vrf default router bgp neighbor swp51 address-family l2vpn-evpn enable on
nv set vrf default router bgp neighbor swp52 address-family l2vpn-evpn enable on

# --- VXLAN VNI for the RoCE tenant network ---
nv set nve vxlan source address 10.0.0.1
nv set bridge domain br_default vlan 100 vni 10100
nv set evpn vni 10100

# --- BFD for fast failure detection on the uplinks ---
nv set vrf default router bgp neighbor swp51 bfd enable on
nv set vrf default router bgp neighbor swp52 bfd enable on
nv set service bfd detect-multiplier 3
nv set service bfd min-rx 100
nv set service bfd min-tx 100

nv config apply
```

## 3. Spine switch (FRR config snippet)

```
router bgp 65000
 bgp router-id 10.0.255.1
 neighbor LEAF peer-group
 neighbor LEAF remote-as external
 neighbor LEAF bfd
 neighbor swp1 interface peer-group LEAF
 neighbor swp2 interface peer-group LEAF
 address-family ipv4 unicast
  maximum-paths 64
 exit-address-family
 address-family l2vpn evpn
  neighbor LEAF activate
  advertise-all-vni
 exit-address-family
```

## 4. Host side (FRR on the GPU node — optional BGP-to-host / EVPN multihoming)

For **EVPN multihoming (ESI-LAG)** or routing on the host, run FRR on the node:

```
# /etc/frr/frr.conf
router bgp 65101
 bgp router-id 10.1.0.1
 neighbor uplink peer-group
 neighbor uplink remote-as external
 neighbor uplink bfd
 neighbor ens1f0 interface peer-group uplink
 neighbor ens1f1 interface peer-group uplink
 address-family ipv4 unicast
  redistribute connected
  maximum-paths 64
 exit-address-family
```

`infra-act` ships this as an optional **FRR DaemonSet** (`bgp.hostRouting=true`).

---

## 5. Validation

```bash
# BGP sessions established on all uplinks
vtysh -c 'show bgp summary'
# EVPN routes (Type-2 MAC/IP, Type-3 IMET) present
vtysh -c 'show bgp l2vpn evpn'
# ECMP next-hops for a remote GPU (should list >1 path)
ip route get 192.168.50.20
# BFD sessions Up with sub-second timers
vtysh -c 'show bfd peers brief'
```

**Healthy signature:** all BGP/BFD sessions `Established`/`Up`, every remote GPU
prefix has **multiple** ECMP next-hops, and path-probe RTTs are even across paths.

---

## 6. Path monitoring (the infra-act piece)

The fabric can be "up" while a single ECMP member silently drops or reorders —
deadly for RDMA. `infra-act` adds a **path-monitor DaemonSet** that:

1. Discovers BGP/BFD peer state (`vtysh`/`gobgp`) and ECMP next-hops per remote.
2. Probes **each path** independently (BFD echo, per-next-hop ping/`mtr`, and
   optional `ib_write_bw` to peers) and records loss/latency/jitter per path.
3. Writes node conditions: `BGPHealthy`, `PathHealthy` (+ which path degraded).
4. Feeds the **remediation controller** (drain/cordon on path loss) and the
   **alert agent** (Photon push: "ECMP path via spine-2 degraded on gpu-node-03").

See `path-monitor/` and `helm/.../templates/path-monitor.yaml`. Tunables live
under `bgp:` and `pathMonitor:` in `values.yaml`.

```
BGP/BFD down  ─┐
ECMP path loss ─┼─► path-monitor ─► node conditions ─► remediation + Photon alert
high jitter   ─┘
```
