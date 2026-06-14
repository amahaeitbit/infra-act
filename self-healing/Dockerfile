# Image for the infra-act control agents (probe, remediation, alerts, path-monitor).
# Includes RDMA tooling so probes can read counters / run ib_* tests.
# IMPORTANT: build from the REPO ROOT so both source dirs are in context:
#   docker build -f self-healing/Dockerfile -t <img> .
FROM nvcr.io/nvidia/mellanox/rdma-tools:latest

RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 curl ca-certificates iputils-ping iproute2 \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /opt/infra-act
COPY self-healing/health-probe.sh /opt/infra-act/health-probe.sh
COPY self-healing/remediation-controller.py /opt/infra-act/remediation-controller.py
COPY self-healing/alert-agent.py /opt/infra-act/alert-agent.py
COPY path-monitor/path-monitor.py /opt/infra-act/path-monitor.py
RUN chmod +x /opt/infra-act/health-probe.sh

# Default command is overridden per-workload by the Helm templates:
#   probe DaemonSet:          /bin/bash health-probe.sh
#   remediation Deployment:   python3 remediation-controller.py
#   alert agent Deployment:   python3 alert-agent.py
#   path-monitor DaemonSet:   python3 path-monitor.py
CMD ["/bin/bash", "/opt/infra-act/health-probe.sh"]


