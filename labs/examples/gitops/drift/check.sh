#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
python3 ../short.py check
app=lab-drift
refresh() { kubectl -n "$DQ_NAMESPACE" annotate application "$app" argocd.argoproj.io/refresh=hard --overwrite; }
kubectl -n "$DQ_NAMESPACE" patch configmap lab-drift-settings --type merge -p '{"data":{"version":"manual"}}'
refresh
kubectl -n "$DQ_NAMESPACE" wait --for=jsonpath='{.status.sync.status}'=OutOfSync application/"$app" --timeout=60s
value=$(kubectl -n "$DQ_NAMESPACE" get cm lab-drift-settings -o jsonpath='{.data.version}')
test "$value" = manual
kubectl -n "$DQ_NAMESPACE" patch application "$app" --type merge -p '{"spec":{"syncPolicy":{"automated":{"enabled":true,"selfHeal":true,"prune":false}}}}'
for _ in $(seq 1 90); do
 value=$(kubectl -n "$DQ_NAMESPACE" get cm lab-drift-settings -o jsonpath='{.data.version}')
 if test "$value" = v1; then break; fi
 sleep 1
done
test "$value" = v1
revision=$(python3 ../short.py prune)
refresh
kubectl -n "$DQ_NAMESPACE" wait --for=jsonpath='{.status.sync.revision}'="$revision" application/"$app" --timeout=120s
kubectl -n "$DQ_NAMESPACE" get cm lab-drift-settings >/dev/null
kubectl -n "$DQ_NAMESPACE" patch application "$app" --type merge -p '{"spec":{"syncPolicy":{"automated":{"prune":true}}}}'
refresh
kubectl -n "$DQ_NAMESPACE" wait --for=delete configmap/lab-drift-settings --timeout=120s
echo 'Self-heal restored drift; prune separately removed the deleted desired object.'
