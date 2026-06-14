# infra-act — Environment Setup

This guide gets the **Kubernetes / Docker tooling** in place so you can render the
Helm chart and run the local demo.

## Required tools

| Tool | Why | Min version |
|------|-----|-------------|
| **docker** (or podman) | container runtime for the local kind cluster | 20+ |
| **kind** | runs Kubernetes-in-Docker for the demo | 0.20+ |
| **kubectl** | talks to the cluster | 1.27+ |
| **helm** | renders/installs the infra-act chart | 3.12+ |

## One-command install

```bash
make setup          # installs docker/colima, kind, kubectl, helm and starts the runtime
make setup-check    # just report what's installed
```

`make setup` calls `scripts/setup-tools.sh`, which:
- on **macOS** uses Homebrew for `docker`/`colima`, and downloads **prebuilt static
  binaries** for `kind` + `helm` into `~/.infra-act/bin` (this avoids Homebrew's
  source build of Go, which needs macOS 12+);
- on **Linux** uses `get.docker.com` + official release binaries.

> Add the local bin dir to your PATH if you used the binary fallback:
> ```bash
> export PATH="$HOME/.infra-act/bin:$PATH"
> ```

## Verified working on this machine

```
docker   /usr/local/bin/docker            Docker version 24.0.6
kubectl  /usr/local/bin/kubectl           client present
kind     ~/.infra-act/bin/kind            kind v0.23.0 go1.21.10 darwin/amd64
helm     ~/.infra-act/bin/helm            v3.15.4
```

Chart validation (no cluster needed):

```bash
make lint
# 1 chart(s) linted, 0 chart(s) failed
# template OK (helm/infra-act)  -> 11 Kubernetes resources rendered
```

Rendered resources from `helm/infra-act`:
`Namespace, ServiceAccount, ClusterRole, ClusterRoleBinding, 2x ConfigMap,
2x DaemonSet, Deployment, SriovNetwork, SriovNetworkNodePolicy`.

## Running things

```bash
# Preview the PFC/ECN/DCQCN tuning the project would apply (zero infra):
make demo-dryrun

# Render the infra-act manifests:
make lint

# Full local self-healing demo (needs a running docker daemon):
make demo
```

### macOS version note
Docker Desktop and Colima/Lima require **macOS 13 (Ventura)+**. On older macOS
(e.g. 11 Big Sur) the docker *daemon* may not start, so `make demo` (which needs a
live kind cluster) won't run locally. Everything else still works:
- `make demo-dryrun` — see the exact PFC/ECN/DCQCN commands
- `make lint` — render/validate all manifests
- point `kubectl`/`helm` at a **remote** cluster and `make install`

```bash
export KUBECONFIG=/path/to/remote/kubeconfig
make preflight && make install
```

## Uninstall the local tools
The binary fallback installs only to `~/.infra-act/bin` — remove with:
```bash
rm -rf ~/.infra-act/bin
```
Homebrew-installed tools: `brew uninstall docker colima` (if desired).
