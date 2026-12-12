#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
python3 ../short.py check
ns=lab-placement
kubectl -n "$ns" wait --for=condition=PodScheduled=false pod/placed --timeout=30s
kubectl -n "$ns" get events --field-selector reason=FailedScheduling
node="${DQ_NODE_NAME%-control-plane}-worker"
original=$(kubectl get node "$node" -o json)
patch=$(jq -ce '
  select(.metadata.labels["lab-zone"] != "nowhere" and
         (.metadata.labels | has("dq-placement-owner") | not)) |
  [{op:"test",path:"/metadata/resourceVersion",value:.metadata.resourceVersion},
   {op:"add",path:"/metadata/labels/dq-placement-owner",value:.metadata.resourceVersion},
   {op:"add",path:"/metadata/labels/lab-zone",value:"nowhere"}]' <<<"$original")
restore=$(jq -c '
  [{op:"test",path:"/metadata/uid",value:.metadata.uid},
   {op:"test",path:"/metadata/labels/lab-zone",value:"nowhere"},
   {op:"test",path:"/metadata/labels/dq-placement-owner",value:.metadata.resourceVersion},
   {op:"remove",path:"/metadata/labels/dq-placement-owner"},
   (if .metadata.labels | has("lab-zone") then
      {op:"replace",path:"/metadata/labels/lab-zone",value:.metadata.labels["lab-zone"]}
    else {op:"remove",path:"/metadata/labels/lab-zone"} end)]' <<<"$original")
restore_zone() {
  kubectl patch node "$node" --type=json -p "$restore" || {
    trap - EXIT
    echo 'Could not restore lab-zone. Check the worker before repeating.' >&2
    exit 1
  }
}
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP
trap restore_zone EXIT
kubectl patch node "$node" --type=json -p "$patch"
kubectl -n "$ns" wait --for=condition=Ready pod/placed --timeout=90s
assigned=$(kubectl -n "$ns" get pod placed -o jsonpath='{.spec.nodeName}')
test "$assigned" = "$node"
restore_zone
trap - EXIT
echo 'Selector filtered nodes; an eligible node allowed scheduling.'
