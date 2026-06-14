# Operator installation (Helm)

These three operators are installed from their upstream Helm repos. `infra-act`
pins them in the umbrella `Chart.yaml`, but you can also install them standalone.

```bash
# Add repos
helm repo add nvidia https://helm.ngc.nvidia.com/nvidia
helm repo add sriov  https://github.com/k8snetworkplumbingwg/sriov-network-operator
helm repo update

# 1) NVIDIA GPU Operator  (drivers, device plugin, DCGM, MIG)
helm upgrade --install gpu-operator nvidia/gpu-operator \
  --namespace gpu-operator --create-namespace \
  --set driver.enabled=true \
  --set dcgmExporter.enabled=true \
  --set mig.strategy=single

# 2) NVIDIA Network Operator  (OFED, RDMA device plugin, nv-peer-mem)
helm upgrade --install network-operator nvidia/network-operator \
  --namespace network-operator --create-namespace
# then apply the NicClusterPolicy:
kubectl apply -f manifests/00-operators/nic-cluster-policy.yaml

# 3) SR-IOV Network Operator
helm upgrade --install sriov-network-operator sriov/sriov-network-operator \
  --namespace sriov-network-operator --create-namespace
```

> After the operators are healthy, apply the `infra-act` network + RoCE layers:
> `make network roce-tune self-healing` (or the umbrella `helm install infra-act`).
