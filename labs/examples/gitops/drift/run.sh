#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
python3 ../short.py run
app=lab-drift
kubectl -n "$DQ_NAMESPACE" wait --for=jsonpath='{.status.operationState.phase}'=Succeeded application/"$app" --timeout=150s
kubectl -n "$DQ_NAMESPACE" wait --for=jsonpath='{.status.sync.status}'=Synced application/"$app" --timeout=60s
kubectl -n "$DQ_NAMESPACE" get application "$app" -o json | jq '{sync:.status.sync.status,health:.status.health.status,operation:.status.operationState.phase}'
