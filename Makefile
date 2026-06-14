# =============================================================================
# infra-act — one-touch lifecycle for the GPU/RoCE stack.
# =============================================================================
SHELL        := /bin/bash
NS           ?= infra-act
CHART        := helm/infra-act
RELEASE      ?= infra-act
KUBECTL      ?= kubectl
HELM         ?= helm

.DEFAULT_GOAL := help

.PHONY: help
help: ## Show this help
	@grep -hE '^[a-zA-Z0-9_-]+:.*?## ' $(MAKEFILE_LIST) \
	  | awk 'BEGIN{FS=":.*?## "}{printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

.PHONY: setup
setup: ## Install local tools (docker/colima, kind, kubectl, helm)
	@bash scripts/setup-tools.sh --start

.PHONY: setup-check
setup-check: ## Report which local tools are installed
	@bash scripts/setup-tools.sh --check

.PHONY: preflight
preflight: ## Validate cluster + hardware readiness
	@bash scripts/preflight.sh


.PHONY: namespaces
namespaces: ## Create operator + infra-act namespaces
	$(KUBECTL) apply -f manifests/00-operators/namespaces.yaml

.PHONY: operators
operators: namespaces ## Install GPU, Network, SR-IOV operators (+ NicClusterPolicy)
	@echo ">> See manifests/00-operators/helm-repos.md for the helm install commands"
	$(HELM) repo add nvidia https://helm.ngc.nvidia.com/nvidia || true
	$(HELM) repo update
	$(HELM) upgrade --install gpu-operator nvidia/gpu-operator \
	  -n gpu-operator --create-namespace
	$(HELM) upgrade --install network-operator nvidia/network-operator \
	  -n network-operator --create-namespace
	$(KUBECTL) apply -f manifests/00-operators/nic-cluster-policy.yaml

.PHONY: network
network: ## Apply SR-IOV node policy + SriovNetwork (Multus NAD)
	$(KUBECTL) apply -f manifests/01-network/sriov-node-policy.yaml
	$(KUBECTL) apply -f manifests/01-network/sriov-network.yaml

.PHONY: roce-tune
roce-tune: ## Deploy the PFC/ECN/DCQCN tuning DaemonSet (via Helm)
	$(HELM) upgrade --install $(RELEASE) $(CHART) -n $(NS) --create-namespace \
	  --set gpuOperator.enabled=false \
	  --set networkOperator.enabled=false \
	  --set sriovOperator.enabled=false \
	  --set selfHealing.enabled=false

.PHONY: self-healing
self-healing: ## Deploy the health probe + remediation controller
	$(HELM) upgrade --install $(RELEASE) $(CHART) -n $(NS) --create-namespace \
	  --set gpuOperator.enabled=false \
	  --set networkOperator.enabled=false \
	  --set sriovOperator.enabled=false \
	  --reuse-values --set selfHealing.enabled=true

.PHONY: install
install: ## Install the full umbrella chart (everything)
	$(HELM) dependency update $(CHART) || true
	$(HELM) upgrade --install $(RELEASE) $(CHART) -n $(NS) --create-namespace \
	  -f $(CHART)/values.yaml

.PHONY: lint
lint: ## Helm lint + render infra-act's own templates (no cluster, no deps)
	$(HELM) lint $(CHART)
	@echo ">> rendering infra-act templates only (external operator sub-charts skipped)"
	@tmp=$$(mktemp -d); cp -r $(CHART)/* $$tmp/; \
	  sed -i.bak '/^dependencies:/,/alias: sriovOperator/d' $$tmp/Chart.yaml; \
	  $(HELM) template $(RELEASE) $$tmp >/dev/null && echo "template OK ($(CHART))"; \
	  rm -rf $$tmp


.PHONY: verify
verify: ## Verify the stack end-to-end
	@bash scripts/verify.sh

.PHONY: nccl-test
nccl-test: ## Deploy the NCCL all-reduce smoke test
	$(KUBECTL) apply -f manifests/02-workloads/nccl-test-job.yaml

.PHONY: uninstall
uninstall: ## Remove infra-act release + workloads
	-$(KUBECTL) delete -f manifests/02-workloads/nccl-test-job.yaml --ignore-not-found
	-$(HELM) uninstall $(RELEASE) -n $(NS)

.PHONY: image
image: ## Build the control-agents image (probe/remediation/alerts/path-monitor)
	docker build -f self-healing/Dockerfile -t ghcr.io/example/infra-act-healer:0.1.0 .


# ---- Local hardware-free demo (kind) --------------------------------------
.PHONY: demo
demo: ## Run the full scripted demo (kind cluster + self-healing tour)
	cd demo && ./demo.sh tour

.PHONY: demo-up
demo-up: ## Create the demo kind cluster + simulated RoCE/GPU nodes
	cd demo && ./demo.sh up && ./demo.sh deploy

.PHONY: demo-dryrun
demo-dryrun: ## Print the PFC/ECN/DCQCN tuning (no cluster, no hardware)
	cd demo && ./demo.sh roce-dryrun

.PHONY: run
run: ## Run ALL individual systems in-process (no cluster/docker/hardware)
	@bash demo/roce-dryrun.sh mlx5_0
	@python3 demo/simulate.py all

.PHONY: run-probe
run-probe: ## System 2 only: the health probe on a simulated fabric
	@python3 demo/simulate.py probe

.PHONY: run-heal
run-heal: ## System 3 only: the remediation escalation state machine
	@python3 demo/simulate.py heal

.PHONY: run-loop
run-loop: ## System 4 only: the closed self-healing loop (fault->heal->recover)
	@python3 demo/simulate.py loop

.PHONY: run-alerts
run-alerts: ## Alert agent demo: Photon notifications to the admin (no cluster)
	@python3 demo/alert-agent-demo.py

.PHONY: run-paths
run-paths: ## Path monitor demo: BGP EVPN + ECMP path health (no cluster)
	@python3 demo/path-monitor-demo.py



# ---- LIVE local demo (Docker Compose — real containers) -------------------
COMPOSE ?= docker compose
COMPOSE_FILE := demo/docker/docker-compose.yml

.PHONY: demo-live
demo-live: ## LIVE: build + start the 6-container self-healing stack on Docker
	@docker info >/dev/null 2>&1 || { echo "Docker daemon not running — start Docker Desktop/colima first"; exit 1; }
	$(COMPOSE) -f $(COMPOSE_FILE) up --build -d
	@echo ""
	@echo "✓ infra-act live demo is up:"
	@echo "    Photon dashboard : http://localhost:9099"
	@echo "    Fabric API       : http://localhost:8088/state"
	@echo ""
	@echo "  Inject a fault:   make demo-live-fault         (path degrade)"
	@echo "                    make demo-live-fault F=pfc_storm"
	@echo "                    make demo-live-fault F=bgp_down"
	@echo "  Logs:             make demo-live-logs"
	@echo "  Tear down:        make demo-live-down"

.PHONY: demo-live-fault
demo-live-fault: ## LIVE: inject a fault (F=path_degrade|pfc_storm|bgp_down N=node)
	@bash demo/docker/fault.sh $(or $(F),path_degrade) $(or $(N),gpu-node-03)

.PHONY: demo-live-heal
demo-live-heal: ## LIVE: manually clear injected faults
	@bash demo/docker/fault.sh heal

.PHONY: demo-live-status
demo-live-status: ## LIVE: print the current fabric/cluster state
	@bash demo/docker/fault.sh status

.PHONY: demo-live-logs
demo-live-logs: ## LIVE: follow all container logs
	$(COMPOSE) -f $(COMPOSE_FILE) logs -f

.PHONY: demo-live-down
demo-live-down: ## LIVE: stop + remove the demo containers
	$(COMPOSE) -f $(COMPOSE_FILE) down


UI_PORT ?= 8090
.PHONY: ui
ui: ## Serve + open the interactive web console (http://localhost:$(UI_PORT))
	@echo ">> Serving ui/ at http://localhost:$(UI_PORT) (Ctrl+C to stop)"
	@lsof -ti:$(UI_PORT) 2>/dev/null | xargs kill -9 2>/dev/null || true
	@( sleep 1; \
	   (command -v open >/dev/null 2>&1 && open "http://localhost:$(UI_PORT)/index.html") || \
	   (command -v xdg-open >/dev/null 2>&1 && xdg-open "http://localhost:$(UI_PORT)/index.html") || \
	   echo "Open http://localhost:$(UI_PORT)/index.html manually." ) &
	@cd ui && python3 -m http.server $(UI_PORT)

.PHONY: ui-stop
ui-stop: ## Stop the UI web server
	@lsof -ti:$(UI_PORT) 2>/dev/null | xargs kill -9 2>/dev/null && echo "UI server stopped" || echo "no UI server running"




.PHONY: demo-down
demo-down: ## Delete the demo kind cluster
	cd demo && ./demo.sh down

