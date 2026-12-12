set -euo pipefail
cd ~/quest
failed=0
set +e
(
set -e
test "$(kubectl get cm/dispatch -o jsonpath='{.data.route}')" = north || {
  printf '%s\n' 'Inspect dispatch route: ✗ [DQ:condition_0]' >&2
  exit 1
}
)
[ $? -eq 0 ] || failed=1
(
set -e
kubectl get deploy/relay -o json | jq -e '
  [.spec.template.spec.containers[] | select(.name == "worker") | .env[] | select(.name == "ROUTE")] |
  length == 1 and (.[0] | (has("value") | not) and .valueFrom.configMapKeyRef.name == "dispatch" and .valueFrom.configMapKeyRef.key == "route")' >/dev/null &&
kubectl get deploy/relay -o json | jq -e '.spec.replicas >= 1 and .status.readyReplicas >= 1' >/dev/null &&
kubectl rollout status deploy/relay --timeout=3s >/dev/null || {
  printf '%s\n' 'Check relay source and rollout: ✗ [DQ:condition_1]' >&2
  exit 1
}
)
[ $? -eq 0 ] || failed=1
(
set -e
if ! route=$(kubectl exec deployment/relay -c worker -- printenv ROUTE); then
  printf '%s\n' 'Worker ROUTE unavailable: ✗ [DQ:condition_2]' >&2
  exit 1
fi
if ! test "$route" = north; then
  printf '%s\n' 'Running worker must expose ROUTE=north: ✗ [DQ:condition_2]' >&2
  exit 1
fi
)
[ $? -eq 0 ] || failed=1
exit "$failed"
