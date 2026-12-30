# Quest 133 · Datadog, 8 March 2023

[Datadog’s report](https://www.datadoghq.com/blog/2023-03-08-multiregion-infrastructure-connectivity-issue/)
describes an automatic systemd security update on Ubuntu 22.04. A redundant
legacy update channel ran in the same time window across five regions. On
running nodes, systemd-networkd (systemd 249) restarted after Cilium had
installed routes. It deleted routes needed for container traffic. A fresh
boot concealed the interaction because networkd started first. Datadog
changed networkd to leave routes intact and disabled the redundant channel
while retaining its managed security update process.

## What the workstation can reproduce

The unprivileged workstation has a separate network namespace. The exercise
runs without a systemd upgrade, a cluster, Cilium or permission to manage
host routes. It reproduces order, route ownership, path loss and recovery.

| Original | Workstation observation | Limit |
| --- | --- | --- |
| Ordinary node boot | `boot:networkd->cni` creates an uplink and then two peer paths | One synthetic node and documentation prefixes |
| Update on a running node | `restart:networkd` runs the same policy on an already populated table | An explicit event replaces package delivery and regional timing |
| Cilium manages container routes | Two peer entries owned by `cni` in `routes.json` | No eBPF, datapath or Cilium agent |
| Loss of reachability | Each valid peer entry permits a TCP loopback exchange | In-process route selection gates real bytes on loopback. The kernel never routes to the example addresses |
| Service route policy | `networkd.json` models link scope and foreign route retention | These teaching keys are not systemd settings |
| Recovery | `reconcile` reinstalls the two paths. Two successive events reapply the policy without another reconciliation | No capacity or fleet recovery timeline |

The first two trace rows illustrate boot and restart using the current policy.
The last three start with the actual exercise table and carry each restart
result into the next. The check requires a complete current table, retained
ownership including the uplink, and delivery to both peers at all three points.
Reinstalling routes alone loses them at the next event. Changing policy
alone does not restore paths that have already disappeared.

The opt-in sandbox test compares the host route tables before and after the
exercise, verifies namespace separation and lack of network administration
capability, and repeats after teardown. Only the test workstation uses the
installation’s disposable Docker network.
