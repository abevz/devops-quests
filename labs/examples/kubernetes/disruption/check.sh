#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
python3 ../short.py check
ns=lab-disruption
kubectl -n "$ns" rollout status deployment/web --timeout=90s
kubectl -n "$ns" wait --for=jsonpath='{.status.currentHealthy}'=2 pdb/web --timeout=30s
# Only evict a Pod controlled by this Deployment, never a label-only match.
deployment=$(kubectl -n "$ns" get deployment web -o jsonpath='{.metadata.uid}')
test -n "$deployment"
rs=$(kubectl -n "$ns" get replicasets -o json | jq -ce --arg uid "$deployment" '
  [.items[] | select(any(.metadata.ownerReferences[]?; .controller and .uid==$uid)) | .metadata.uid]')
request=$(kubectl -n "$ns" get pods -l app=web -o json | jq -ce --argjson rs "$rs" --arg ns "$ns" '
  [.items[] | select(.metadata.deletionTimestamp==null and
    any(.metadata.ownerReferences[]?; .controller and (.uid as $id | $rs | index($id)!=null)))] |
  select(length==2) | .[0].metadata |
  {apiVersion:"policy/v1",kind:"Eviction",metadata:{name,namespace:$ns},deleteOptions:{preconditions:{uid}}}')
pod=$(jq -er .metadata.name <<<"$request")
evict() {
  kubectl create --raw "/api/v1/namespaces/$ns/pods/$pod/eviction" -f - <<<"$request"
}
if denied=$(evict 2>&1); then echo 'Expected PDB denial'; exit 1; fi
grep -q 'disruption budget' <<<"$denied"
kubectl -n "$ns" patch pdb web --type merge -p '{"spec":{"minAvailable":1}}'
kubectl -n "$ns" wait --for=jsonpath='{.status.disruptionsAllowed}'=1 pdb/web --timeout=30s
evict
kubectl -n "$ns" rollout status deployment/web --timeout=90s
echo 'The eviction API respected the PDB.'
