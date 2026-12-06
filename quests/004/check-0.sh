set -euo pipefail
cd ~/quest
failed=0
set +e
(
set -e
kubectl get deploy/standby -o json | jq -e '.spec.replicas >= 1 and .status.readyReplicas >= 1' >/dev/null &&
kubectl rollout status deploy/standby --timeout=3s >/dev/null || {
  printf '%s\n' 'Standby must remain available: ✗ [DQ:condition_0]' >&2
  exit 1
}
)
[ $? -eq 0 ] || failed=1
(
set -e
dq_probe_output=$(mktemp)
trap 'rm -f "$dq_probe_output"' EXIT
set +e
(
set -euo pipefail
python3 -I - <<'DQ_PY'
import json
import subprocess
from dq_check import current_pods

def get(resource, *args):
    return json.loads(subprocess.check_output(['kubectl', 'get', resource, *args, '-o', 'json']))

pods = current_pods(get('deploy/relay'), get('replicasets'), get('pods'))

service = get('svc/arrivals')
assert service['spec'].get('selector')
uids = {p['metadata']['uid'] for p in pods}
slices = get('endpointslices', '-l', 'kubernetes.io/service-name=arrivals')
ready = [e for s in slices['items'] for e in s.get('endpoints', []) if e.get('conditions', {}).get('ready') is True]
assert ready and all(e.get('targetRef', {}).get('kind') == 'Pod' and e['targetRef'].get('uid') in uids for e in ready)
DQ_PY
) >"$dq_probe_output" 2>/dev/null
dq_probe_status=$?
set -e
cat "$dq_probe_output"
if [ "$dq_probe_status" -ne 0 ] && ! grep -Eq '\[DQ:[a-z0-9_]+\]' "$dq_probe_output"; then
  printf '%s\n' 'Ready arrivals endpoints must target relay Pods: ✗ [DQ:probe_0_1]'
fi
test "$dq_probe_status" -eq 0
)
[ $? -eq 0 ] || failed=1
exit "$failed"
