# infra-act — Flow Diagrams

Visual flows for setup, deployment, runtime data path, and the self-healing loop.
Diagrams use [Mermaid](https://mermaid.js.org/) (renders on GitHub & VS Code with the
Markdown Preview Mermaid extension). ASCII fallbacks are included where useful.

---

## 1. Tool setup & demo bootstrap flow

```mermaid
flowchart TD
    A([make setup]) --> B{OS?}
    B -->|macOS| C[ensure Homebrew]
    B -->|Linux| D[get.docker.com]
    C --> E[brew install colima docker kind kubectl helm]
    D --> F[apt/curl install kind kubectl helm]
    E --> G[colima start --cpu 4 --memory 8]
    F --> H[systemctl enable --now docker]
    G --> I{docker info OK?}
    H --> I
    I -->|yes| J([make demo])
    I -->|no| K[warn: start runtime manually]
    J --> L[kind create cluster]
    L --> M[label nodes as RoCE/GPU]
    M --> N[deploy remediation controller]
    N --> O([cluster ready])
```

---

## 2. Production deployment flow (real hardware)

```mermaid
flowchart TD
    P0([make preflight]) --> P1{cluster + ConnectX + GPU ready?}
    P1 -->|no| PX[fix hardware / NFD labels]
    P1 -->|yes| P2[make operators]
    P2 --> P2a[GPU Operator: driver, device-plugin, DCGM]
    P2 --> P2b[Network Operator: OFED, RDMA dev plugin, nv-peer-mem]
    P2 --> P2c[SR-IOV Operator]
    P2a --> P3[make network]
    P2b --> P3
    P2c --> P3
    P3 --> P3a[SriovNetworkNodePolicy: provision VFs]
    P3 --> P3b[SriovNetwork: NetworkAttachmentDefinition]
    P3a --> P4[make roce-tune]
    P3b --> P4
    P4 --> P4a[roce-tune DaemonSet applies PFC/ECN/DCQCN]
    P4a --> P5[make self-healing]
    P5 --> P5a[health probe DaemonSet + remediation controller]
    P5a --> P6[make verify + nccl-test]
    P6 --> P7([lossless RoCEv2 GPU fabric live])
```

ASCII summary of the install order:

```
preflight ─► operators ─► network ─► roce-tune ─► self-healing ─► verify
   │            │            │            │             │            │
 checks      GPU/NIC/      VFs +       PFC/ECN/      probe +      NCCL
 hw+k8s      SR-IOV       Multus NAD    DCQCN       remediation  all-reduce
```

---

## 3. Runtime data path (how a GPU packet stays lossless)

```mermaid
flowchart LR
    subgraph NodeA[GPU Node A]
        GA[GPU] -->|GPUDirect RDMA| NICA[ConnectX VF<br/>DSCP 26 / prio 3]
    end
    subgraph Fabric[Leaf/Spine Fabric]
        SW1[Leaf switch<br/>PFC CoS3 + WRED/ECN]
        SW2[Spine]
        SW1 --- SW2
    end
    subgraph NodeB[GPU Node B]
        NICB[ConnectX VF] -->|GPUDirect RDMA| GB[GPU]
    end
    NICA -->|RoCEv2 UDP/IP| SW1
    SW2 -->|RoCEv2 UDP/IP| NICB
    SW1 -. ECN mark on congestion .-> NICB
    NICB -. CNP back to sender .-> NICA
    NICA -. DCQCN throttles rate .-> NICA
```

**Congestion control interplay:**

```
queue builds ─► switch ECN-marks ─► receiver NIC emits CNP ─► sender DCQCN cuts rate
                      │                                                    │
                      └── only if queue still grows ──► PFC PAUSE (last resort) ──┘
```

---

## 4. Self-healing control loop

```mermaid
flowchart TD
    H1[health probe DaemonSet] -->|every 30s| H2{measure}
    H2 --> H2a[link state]
    H2 --> H2b[PFC pause rate]
    H2 --> H2c[ECN/CNP counters]
    H2 --> H2d[RDMA port ACTIVE?]
    H2 --> H2e[GPU/DCGM health]
    H2a --> H3[write node conditions<br/>RoCEHealthy / RDMADeviceHealthy / GPUHealthy]
    H2b --> H3
    H2c --> H3
    H2d --> H3
    H2e --> H3
    H3 --> C1[remediation controller watches]
    C1 --> C2{any condition False?}
    C2 -->|no| C3[reset node to stage 0<br/>uncordon if needed]
    C2 -->|yes| C4{cooldown elapsed?}
    C4 -->|no| C1
    C4 -->|yes| C5[escalate one stage]
    C5 --> S1[Stage1: restart device-plugin + reapply RoCE tuning]
    S1 --> S2[Stage2: reset NIC]
    S2 --> S3[Stage3: cordon]
    S3 --> S4[Stage4: drain - respect PDB/maxUnavailable]
    S4 --> S5[Stage5: fence - NHC reboot]
    C3 --> H1
    S1 --> H1
    S2 --> H1
    S3 --> H1
    S4 --> H1
    S5 --> H1
```

Escalation state machine (ASCII):

```
            condition False (after cooldown each step)
 stage0 ─► stage1 ─► stage2 ─► stage3 ─► stage4 ─► stage5
   ▲  restart+   reset    cordon    drain    fence
   │  reapply     NIC
   │
   └────────── condition clears at ANY stage → back to stage0 (uncordon) ──────────┘
```

---

## 5. Component interaction overview

```mermaid
flowchart TB
    subgraph Operators
        GPUOP[GPU Operator]
        NETOP[Network Operator]
        SRIOVOP[SR-IOV Operator]
    end
    subgraph infra-act
        ROCE[roce-tune DaemonSet<br/>PFC/ECN/DCQCN]
        PROBE[health probe DaemonSet]
        CTRL[remediation controller]
    end
    NODE[(ConnectX NIC + GPU node)]

    GPUOP --> NODE
    NETOP --> NODE
    SRIOVOP --> NODE
    ROCE --> NODE
    PROBE --> NODE
    PROBE -->|node conditions| CTRL
    CTRL -->|cordon/drain/reset| NODE
    CTRL -->|kick| ROCE
    CTRL -->|restart| SRIOVOP
```

---

### Rendering tips
- **GitHub**: renders Mermaid automatically in Markdown.
- **VS Code**: install *Markdown Preview Mermaid Support*, then open Preview (⇧⌘V).
- **Export to PNG/SVG**: paste into <https://mermaid.live> or run
  `npx @mermaid-js/mermaid-cli -i docs/flow-diagram.md -o flow.png`.
