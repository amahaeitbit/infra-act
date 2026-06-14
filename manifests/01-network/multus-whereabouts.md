# Multus + whereabouts

Multus enables multiple network interfaces per pod (the default cluster CNI +
the RoCE SR-IOV VF). whereabouts provides cluster-wide IPAM.

```bash
# Multus CNI (thick plugin DaemonSet)
kubectl apply -f \
  https://raw.githubusercontent.com/k8snetworkplumbingwg/multus-cni/master/deployments/multus-daemonset-thick.yml

# whereabouts IPAM
kubectl apply -f \
  https://raw.githubusercontent.com/k8snetworkplumbingwg/whereabouts/master/doc/crds/daemonset-install.yaml
kubectl apply -f \
  https://raw.githubusercontent.com/k8snetworkplumbingwg/whereabouts/master/doc/crds/whereabouts.cni.cncf.io_ippools.yaml
kubectl apply -f \
  https://raw.githubusercontent.com/k8snetworkplumbingwg/whereabouts/master/doc/crds/whereabouts.cni.cncf.io_overlappingrangeipreservations.yaml
```

The SR-IOV operator turns `SriovNetwork/roce-sriov-net` into a
`NetworkAttachmentDefinition` in the `infra-act` namespace. Pods opt-in with:

```yaml
metadata:
  annotations:
    k8s.v1.cni.cncf.io/networks: roce-sriov-net
```
