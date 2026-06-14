# Lightweight image for the LIVE docker-compose demo (no GPU/RDMA base needed).
# Runs the infra-act demo agents as real containers.
FROM python:3.12-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends iputils-ping iproute2 curl \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /opt/infra-act
COPY demo/docker/agents/ /opt/infra-act/

# Default is the fabric simulator; overridden per-service in docker-compose.yml.
CMD ["python3", "/opt/infra-act/fabric_sim.py"]
