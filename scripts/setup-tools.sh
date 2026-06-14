#!/usr/bin/env bash

# =============================================================================
# infra-act — tool bootstrap
# =============================================================================
# Installs the tools needed to run the local demo:
#   - a container runtime (Docker Desktop OR Colima on macOS; docker engine on Linux)
#   - kind     (Kubernetes-in-Docker)
#   - kubectl  (Kubernetes CLI)
#   - helm     (Kubernetes package manager)
#
# Safe to re-run (idempotent): it skips anything already installed.
#
#   ./scripts/setup-tools.sh            # detect + install missing tools
#   ./scripts/setup-tools.sh --check    # only report what's installed
#   ./scripts/setup-tools.sh --start    # also start the container runtime
# =============================================================================
set -uo pipefail

C_B='\033[34m'; C_G='\033[32m'; C_Y='\033[33m'; C_R='\033[31m'; C_0='\033[0m'
info() { echo -e "${C_B}==>${C_0} $*"; }
ok()   { echo -e "${C_G}[ok]${C_0} $*"; }
warn() { echo -e "${C_Y}[!]${C_0} $*"; }
err()  { echo -e "${C_R}[x]${C_0} $*" >&2; }

OS="$(uname -s)"
ARCH="$(uname -m)"
MODE="${1:-install}"

have() { command -v "$1" >/dev/null 2>&1; }

# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------
report() {
  info "Tool status:"
  for t in docker colima kind kubectl helm brew; do
    if have "$t"; then
      printf "  ${C_G}%-9s${C_0} %s\n" "$t" "$(command -v "$t")"
    else
      printf "  ${C_Y}%-9s${C_0} not installed\n" "$t"
    fi
  done
  echo
  if docker info >/dev/null 2>&1; then ok "docker daemon is RUNNING"
  else warn "docker daemon is NOT running (start Docker Desktop or run: colima start)"; fi
}

# ---------------------------------------------------------------------------
# Homebrew (macOS package manager)
# ---------------------------------------------------------------------------
ensure_brew() {
  if have brew; then return; fi
  info "Installing Homebrew (required on macOS)..."
  /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)" \
    || { err "Homebrew install failed"; exit 1; }
  # add brew to PATH for this session (Apple Silicon vs Intel)
  if [[ -x /opt/homebrew/bin/brew ]]; then eval "$(/opt/homebrew/bin/brew shellenv)"; fi
  if [[ -x /usr/local/bin/brew ]]; then eval "$(/usr/local/bin/brew shellenv)"; fi
  ok "Homebrew installed"
}

# ---------------------------------------------------------------------------
# Per-tool installers
# ---------------------------------------------------------------------------
install_kubectl() {
  have kubectl && { ok "kubectl present"; return; }
  info "Installing kubectl..."
  case "$OS" in
    Darwin) brew install kubectl ;;
    Linux)
      local ver; ver="$(curl -fsSL https://dl.k8s.io/release/stable.txt)"
      local a="amd64"; [[ "$ARCH" == "aarch64" || "$ARCH" == "arm64" ]] && a="arm64"
      curl -fsSLo /tmp/kubectl "https://dl.k8s.io/release/${ver}/bin/linux/${a}/kubectl"
      chmod +x /tmp/kubectl && sudo mv /tmp/kubectl /usr/local/bin/kubectl ;;
  esac
  have kubectl && ok "kubectl installed" || err "kubectl install failed"
}

# Where to drop user-local binaries (no sudo needed, on PATH for the demo).
BINDIR="${INFRA_ACT_BINDIR:-$HOME/.infra-act/bin}"
darwin_arch() { [[ "$ARCH" == "arm64" ]] && echo arm64 || echo amd64; }
linux_arch()  { [[ "$ARCH" == "aarch64" || "$ARCH" == "arm64" ]] && echo arm64 || echo amd64; }

# Download a prebuilt static binary (works on old macOS where brew's Go build fails).
install_kind() {
  have kind && { ok "kind present"; return; }
  info "Installing kind (prebuilt binary)..."
  mkdir -p "$BINDIR"
  local os a url
  case "$OS" in Darwin) os=darwin; a=$(darwin_arch);; Linux) os=linux; a=$(linux_arch);; esac
  url="https://kind.sigs.k8s.io/dl/v0.23.0/kind-${os}-${a}"
  if curl -fsSLo "$BINDIR/kind" "$url"; then
    chmod +x "$BINDIR/kind"; export PATH="$BINDIR:$PATH"
    ok "kind installed to $BINDIR/kind"
  else
    err "kind download failed ($url)"
  fi
}

install_helm() {
  have helm && { ok "helm present"; return; }
  info "Installing helm (prebuilt binary)..."
  mkdir -p "$BINDIR"
  local os a ver url tmp
  case "$OS" in Darwin) os=darwin; a=$(darwin_arch);; Linux) os=linux; a=$(linux_arch);; esac
  ver="v3.15.4"
  url="https://get.helm.sh/helm-${ver}-${os}-${a}.tar.gz"
  tmp="$(mktemp -d)"
  if curl -fsSL "$url" | tar -xz -C "$tmp" 2>/dev/null && [[ -f "$tmp/${os}-${a}/helm" ]]; then
    mv "$tmp/${os}-${a}/helm" "$BINDIR/helm"; chmod +x "$BINDIR/helm"
    export PATH="$BINDIR:$PATH"
    ok "helm installed to $BINDIR/helm"
  else
    err "helm download failed ($url)"
  fi
  rm -rf "$tmp"
}


install_runtime() {
  if have docker && docker info >/dev/null 2>&1; then ok "docker runtime present + running"; return; fi
  case "$OS" in
    Darwin)
      # Prefer Colima (lightweight, CLI-only). Falls back to Docker Desktop note.
      if ! have docker; then info "Installing docker CLI..."; brew install docker; fi
      if ! have colima; then info "Installing Colima (container runtime)..."; brew install colima; fi
      ok "runtime tooling installed (start it with: colima start)"
      ;;
    Linux)
      if ! have docker; then
        info "Installing Docker engine via get.docker.com..."
        curl -fsSL https://get.docker.com | sh
        sudo usermod -aG docker "$USER" || true
        warn "you may need to log out/in for docker group membership to apply"
      fi
      ;;
  esac
}

start_runtime() {
  if docker info >/dev/null 2>&1; then ok "docker daemon already running"; return; fi
  case "$OS" in
    Darwin)
      if have colima; then
        info "Starting Colima (4 CPU / 8GB — enough for kind)..."
        colima start --cpu 4 --memory 8 || err "colima start failed"
      else
        warn "Start Docker Desktop manually, then re-run with --start"
      fi
      ;;
    Linux)
      info "Starting docker service..."
      sudo systemctl enable --now docker || true
      ;;
  esac
  docker info >/dev/null 2>&1 && ok "docker daemon is running" || warn "docker still not reachable"
}

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
case "$MODE" in
  --check|check)
    report
    exit 0
    ;;
esac

info "infra-act tool setup (OS=$OS ARCH=$ARCH)"

# macOS version guard: Colima/Lima + Docker Desktop require macOS 13+.
# On older macOS (e.g. 11 Big Sur) the runtime can't run, so steer the user
# to the no-cluster path (make demo-dryrun) which needs zero infrastructure.
if [[ "$OS" == "Darwin" ]]; then
  MACOS_MAJOR="$(sw_vers -productVersion 2>/dev/null | cut -d. -f1)"
  if [[ -n "$MACOS_MAJOR" && "$MACOS_MAJOR" -lt 13 ]]; then
    warn "Detected macOS $(sw_vers -productVersion). Colima/Docker Desktop need macOS 13+."
    warn "A local kind cluster may not run here. You can still:"
    echo  "    • preview the PFC/ECN/DCQCN tuning:   make demo-dryrun"
    echo  "    • lint/render the Helm chart:         make lint"
    echo  "    • run against a REMOTE cluster:       export KUBECONFIG=... ; make install"
    echo
    warn "Continuing to install CLIs (kubectl/kind/helm) anyway; runtime is best-effort."
  fi
  ensure_brew
fi


install_runtime
install_kubectl
install_kind
install_helm

if [[ "$MODE" == "--start" || "$MODE" == "start" ]]; then
  start_runtime
fi

echo
report
echo
ok "Setup complete."
echo "Next steps:"
echo "  1) Ensure the runtime is up:   ./scripts/setup-tools.sh --start"
echo "  2) Launch the demo:            make demo        (or: cd demo && ./demo.sh tour)"
echo "  3) No-cluster tuning preview:  make demo-dryrun"
