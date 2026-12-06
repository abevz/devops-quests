set -euo pipefail
cd ~/quest
failed=0
set +e
(
set -e
kubectl get deploy/relay -o json | jq -e '.spec.replicas >= 1 and .status.readyReplicas >= 1' >/dev/null &&
kubectl rollout status deploy/relay --timeout=3s >/dev/null || {
  printf '%s\n' 'Deployment relay needs an available replica: ✗ [DQ:condition_0]' >&2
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

import os
from dq_check import pod_worker, ready_image
assert pods and all(ready_image(p, os.environ['DQ_APP_IMAGE']) and
                    pod_worker(p).get('imagePullPolicy') == 'Never' for p in pods)
DQ_PY
) >"$dq_probe_output" 2>/dev/null
dq_probe_status=$?
set -e
cat "$dq_probe_output"
if [ "$dq_probe_status" -ne 0 ] && ! grep -Eq '\[DQ:[a-z0-9_]+\]' "$dq_probe_output"; then
  printf '%s\n' 'Check worker image and pull policy: ✗ [DQ:probe_0_1]'
fi
test "$dq_probe_status" -eq 0
)
[ $? -eq 0 ] || failed=1
exit "$failed"
