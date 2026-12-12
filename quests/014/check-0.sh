set -euo pipefail
cd ~/quest
failed=0
set +e
(
set -e
grep -Fx 'route must equal north' diagnosis.txt || {
  code=$?
  printf '%s\n' 'diagnosis.txt contains the exact route error: ✗ [DQ:condition_0]' >&2
  exit "$code"
}
)
[ $? -eq 0 ] || failed=1
(
set -e
test "$(kubectl get cm/route -o jsonpath='{.data.name}')" = north &&
kubectl get deploy/route-worker -o json | jq -e '
  [.spec.template.spec.containers[] | select(.name == "worker") | .env[] | select(.name == "ROUTE")] |
  length == 1 and (.[0] | (has("value") | not) and .valueFrom.configMapKeyRef.name == "route" and .valueFrom.configMapKeyRef.key == "name")' >/dev/null || {
  printf '%s\n' 'Check route ConfigMap and worker reference: ✗ [DQ:condition_1]' >&2
  exit 1
}
)
[ $? -eq 0 ] || failed=1
(
set -e
kubectl get deploy/route-worker -o json | jq -e '.spec.replicas >= 1 and .status.readyReplicas >= 1' >/dev/null &&
kubectl rollout status deploy/route-worker --timeout=3s >/dev/null &&
route=$(kubectl exec deploy/route-worker -c worker -- printenv ROUTE) || {
  printf '%s\n' 'Rollout or worker environment unavailable: ✗ [DQ:condition_2]' >&2
  exit 1
}
test "$route" = north || {
  printf '%s\n' 'Running worker must expose ROUTE=north: ✗ [DQ:condition_2]' >&2
  exit 1
}
)
[ $? -eq 0 ] || failed=1
exit "$failed"
