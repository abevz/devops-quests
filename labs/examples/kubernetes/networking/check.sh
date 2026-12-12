#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
python3 ../short.py check
ns=lab-networking
kubectl -n "$ns" wait --for=condition=Ready pod/web --timeout=90s
count=$(kubectl -n "$ns" get endpointslice -l kubernetes.io/service-name=web -o json | jq '[.items[].endpoints[]?] | length')
test "$count" = 0
kubectl -n "$ns" patch service web --type merge -p '{"spec":{"selector":{"app":"web"}}}'
for _ in $(seq 1 30); do
 # The Pod hostname is also "web" in /etc/hosts; the FQDN selects Service DNS.
 if kubectl -n "$ns" exec web -- wget -qO- -T 2 "http://web.$ns.svc.cluster.local" | grep -x lab-network >/dev/null; then
   kubectl -n "$ns" get endpointslice -l kubernetes.io/service-name=web; exit 0
 fi
 sleep 1
done
exit 1
