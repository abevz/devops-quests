set -euo pipefail
cd ~/quest
failed=0
set +e
(
set -e
set +e
(
set -e
test "$(cat /run/dq/facts/0/initial-throttled)" -ge 10
)
code=$?
set -e
if [ "$code" -ne 0 ]; then
  printf '%s\n' 'The frozen baseline sample could not be verified: ✗ [DQ:performance_baseline]' >&2
  exit "$code"
fi
)
[ $? -eq 0 ] || failed=1
(
set -e
set +e
(
set -e
kubectl get deployment board -o json | jq -e '.spec.replicas==1' >/dev/null
)
code=$?
set -e
if [ "$code" -ne 0 ]; then
  printf '%s\n' 'The producer replica count could not be verified: ✗ [DQ:performance_replicas]' >&2
  exit "$code"
fi
)
[ $? -eq 0 ] || failed=1
(
set -e
dq_probe_output=$(mktemp)
trap 'rm -f "$dq_probe_output"' EXIT
set +e
(
set -euo pipefail
document=$(kubectl get deployment board -o json 2>/dev/null || true)
python3 -I - /dev/fd/3 3<<<"$document" <<'DQ_QUANTITY'
import json, sys
from decimal import InvalidOperation
from dq_check import quantity, read_argument, workload_worker as worker

sys.argv = [read_argument(value) for value in sys.argv]

try:
    resources=worker(json.loads(sys.argv[1])).get("resources",{})
except (KeyError,ValueError,TypeError,AttributeError):
    resources={}
failed=False
for category,name,expected,marker,label in [('requests', 'cpu', '50m', None, None), ('limits', 'cpu', '50m', None, None), ('requests', 'memory', '8Mi', None, None), ('limits', 'memory', '32Mi', None, None)]:
    try:
        ok=quantity(resources.get(category,{}).get(name), dialect="typed_ascii")==quantity(expected, dialect="typed_ascii")
    except (KeyError,ValueError,TypeError,AttributeError,InvalidOperation,OverflowError):
        ok=False
    if not ok:
        failed=True
        if marker:
            print(label+": ✗ [DQ:"+marker+"]")
sys.exit(failed)
DQ_QUANTITY
) >"$dq_probe_output" 2>/dev/null
dq_probe_status=$?
set -e
cat "$dq_probe_output"
if [ "$dq_probe_status" -ne 0 ] && ! grep -Eq '\[DQ:[a-z0-9_]+\]' "$dq_probe_output"; then
printf '%s\n' 'Current inputs could not verify this objective: ✗ [DQ:probe_0_2]'
fi
rm -f "$dq_probe_output"
trap - EXIT
test "$dq_probe_status" -eq 0
)
[ $? -eq 0 ] || failed=1
(
set -e
dq_probe_output=$(mktemp)
trap 'rm -f "$dq_probe_output"' EXIT
set +e
(
set -euo pipefail
set +e
(
set -euo pipefail
set -euo pipefail
# Measure the serving container directly; the player's worksheet cannot supply this evidence.
sample=$(timeout 8s kubectl exec --pod-running-timeout=2s deployment/board -c worker -- sh -c '
read_throttled() {
 while read -r key value rest; do
  if test "$key" = nr_throttled; then printf "%s\n" "$value"; return; fi
 done < /sys/fs/cgroup/cpu.stat
 return 1
}
before=$(read_throttled) || exit 1
sleep 2
after=$(read_throttled) || exit 1
case "$before:$after" in *[!0-9:]*|:*|*:) exit 1;; esac
test "$after" -ge "$before" || exit 1
printf "%s\n" "$((after-before))"
')
if ! [[ "$sample" =~ ^[0-9]+$ ]] || ! test "$sample" -le 5; then exit 1; fi
)
dq_legacy_status=$?
set -e
if [ "$dq_legacy_status" -ne 0 ]; then
 printf '%s\n' 'The native sample or serving condition is unmet: ✗ [DQ:performance_sample]'
 exit 1
fi
if ! body=$(timeout 4s kubectl exec --pod-running-timeout=2s deployment/board -c worker -- wget -qO- -T 3 http://board:8080); then
  printf '%s\n' 'Serving response unavailable: ✗ [DQ:performance_sample]'
  exit 1
fi
if ! test "$body" = north-94; then
  printf '%s\n' 'Unexpected serving response: ✗ [DQ:performance_sample]'
  exit 1
fi
python3 -I - <<'DQ_PERFORMANCE'
import json
import subprocess
import sys
import time
from decimal import Decimal, InvalidOperation
from pathlib import Path

from dq_check import workload_worker

failed = False

def require(value, marker):
    global failed
    if not value:
        print('Performance condition is unmet: ✗ [DQ:' + marker + ']')
        failed = True

def command(args, marker):
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=15)
        if result.returncode:
            raise ValueError('Current workload observation failed')
        return result.stdout
    except (ValueError, OSError, subprocess.SubprocessError):
        print('Current performance inputs are unavailable: ✗ [DQ:' + marker + ']')
        sys.exit(1)

def document(args, marker):
    return json.loads(command(args, marker))

def get(kind, name, marker='performance_identity'):
    return document(['kubectl', 'get', kind, name, '-o', 'json'], marker)

def same_image(actual, expected):
    digest = expected.partition('@')[2]
    return actual == expected or bool(digest) and isinstance(actual, str) and actual.partition('@')[2] == digest

facts = json.loads(Path('/run/dq/facts/0/performance-identities.json').read_text())
contract = facts['contract']
for key, original in facts['identities'].items():
    kind, name = key.split('/', 1)
    current = get(kind, name)
    require(current.get('metadata', {}).get('uid') == original, 'performance_identity')
    if kind == 'deployment':
        require(same_image(workload_worker(current).get('image'), facts['image']), 'performance_image')
policy = get('configmap', contract['policyConfigMap'], 'performance_policy')
require(all(policy.get('data', {}).get(k) == v for k, v in facts['policy'].items()), 'performance_policy')
sys.exit(int(failed))
DQ_PERFORMANCE
) >"$dq_probe_output" 2>/dev/null
dq_probe_status=$?
set -e
cat "$dq_probe_output"
if [ "$dq_probe_status" -ne 0 ] && ! grep -Eq '\[DQ:[a-z0-9_]+\]' "$dq_probe_output"; then
 printf '%s\n' 'Current inputs could not verify this objective: ✗ [DQ:probe_0_3]'
fi
rm -f "$dq_probe_output"
trap - EXIT
test "$dq_probe_status" -eq 0
)
[ $? -eq 0 ] || failed=1
(
set -e
set +e
(
set -e
kubectl get deployment board -o json | jq -e '.status.readyReplicas==1' >/dev/null
)
code=$?
set -e
if [ "$code" -ne 0 ]; then
  printf '%s\n' 'The producer ready replica count could not be verified: ✗ [DQ:performance_ready]' >&2
  exit "$code"
fi
)
[ $? -eq 0 ] || failed=1
(
set -e
dq_probe_output=$(mktemp)
trap 'rm -f "$dq_probe_output"' EXIT
set +e
(
set -euo pipefail
set +e
(
set -euo pipefail
sample=$(bash measure.sh)
if ! [[ "$sample" =~ ^[0-9]+$ ]] || ! test "$sample" -le 5; then printf "Idle sample still throttled: %s\n" "$sample" >&2; exit 1; fi
)
dq_legacy_status=$?
set -e
if [ "$dq_legacy_status" -ne 0 ]; then
 printf '%s\n' 'The native sample or serving condition is unmet: ✗ [DQ:performance_sample]'
 exit 1
fi
python3 -I - <<'DQ_PERFORMANCE'
import json
import subprocess
import sys
import time
from decimal import Decimal, InvalidOperation
from pathlib import Path

from dq_check import workload_worker

failed = False

def require(value, marker):
    global failed
    if not value:
        print('Performance condition is unmet: ✗ [DQ:' + marker + ']')
        failed = True

def command(args, marker):
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=15)
        if result.returncode:
            raise ValueError('Current workload observation failed')
        return result.stdout
    except (ValueError, OSError, subprocess.SubprocessError):
        print('Current performance inputs are unavailable: ✗ [DQ:' + marker + ']')
        sys.exit(1)

def document(args, marker):
    return json.loads(command(args, marker))

def get(kind, name, marker='performance_identity'):
    return document(['kubectl', 'get', kind, name, '-o', 'json'], marker)

def same_image(actual, expected):
    digest = expected.partition('@')[2]
    return actual == expected or bool(digest) and isinstance(actual, str) and actual.partition('@')[2] == digest

facts = json.loads(Path('/run/dq/facts/0/performance-identities.json').read_text())
contract = facts['contract']
def cadence(value):
    if not isinstance(value, str) or not value.isascii():
        return None
    try:
        number = Decimal(value)
        return number if number.is_finite() and number > 0 else None
    except (InvalidOperation, ValueError, OverflowError):
        return None

expected_cadence = cadence(facts['policy']['POLL_DELAY'])
require(expected_cadence is not None, 'performance_policy')

def read_progress(consumer):
    # Observe in the consumer's budget, not in the 50m serving cgroup whose
    # existing independent CPU sampler must remain free of new probe work.
    progress_marker = 'performance_progress_' + consumer['deployment'].replace('-', '_')
    uri = 'http://' + consumer['service'] + ':' + str(contract['servicePort']) + contract['progressPath']
    result = document(['kubectl', 'exec', 'deployment/' + consumer['deployment'], '-c', 'worker', '--', 'wget', '-qO-', '-T', '3', uri], progress_marker)
    valid = isinstance(result, dict) and type(result.get('sequence')) is int and result['sequence'] >= 0 and result.get('route') == contract['producer']['response'] and result.get('policy_id') == facts['policy']['POLICY_ID'] and cadence(result.get('delay')) == expected_cadence
    require(valid, progress_marker)
    return result if valid else None

for consumer in contract['consumers']:
    name = consumer['deployment']
    consumer_marker = 'performance_consumer_' + name.replace('-', '_')
    deployment = get('deployment', name, consumer_marker)
    require(deployment.get('spec', {}).get('replicas', 1) == consumer['replicas'] and deployment.get('status', {}).get('readyReplicas') == consumer['replicas'], consumer_marker)
    command(['kubectl', 'rollout', 'status', 'deployment/' + name, '--timeout=3s'], consumer_marker)
    service = get('service', consumer['service'], consumer_marker)
    selector = service.get('spec', {}).get('selector', {})
    labels = deployment.get('spec', {}).get('template', {}).get('metadata', {}).get('labels', {})
    ports = [p for p in service.get('spec', {}).get('ports', []) if p.get('port') == contract['servicePort'] and p.get('protocol', 'TCP') == 'TCP']
    require(service.get('spec', {}).get('type', 'ClusterIP') == 'ClusterIP' and bool(selector) and all(labels.get(k) == v for k, v in selector.items()) and len(ports) == 1, consumer_marker)
    for variable, expected in facts['policy'].items():
        actual = command(['kubectl', 'exec', 'deployment/' + name, '-c', 'worker', '--', 'printenv', variable], consumer_marker).strip()
        require(cadence(actual) == expected_cadence if variable == 'POLL_DELAY' else actual == expected, consumer_marker)
first = {consumer['deployment']: read_progress(consumer) for consumer in contract['consumers']}
time.sleep(2.2)
for consumer in contract['consumers']:
    second = read_progress(consumer)
    before = first[consumer['deployment']]
    require(before is not None and second is not None and second['sequence'] > before['sequence'], 'performance_progress_' + consumer['deployment'].replace('-', '_'))
sys.exit(int(failed))
DQ_PERFORMANCE
) >"$dq_probe_output" 2>/dev/null
dq_probe_status=$?
set -e
cat "$dq_probe_output"
if [ "$dq_probe_status" -ne 0 ] && ! grep -Eq '\[DQ:[a-z0-9_]+\]' "$dq_probe_output"; then
 printf '%s\n' 'Current inputs could not verify this objective: ✗ [DQ:probe_0_5]'
fi
rm -f "$dq_probe_output"
trap - EXIT
test "$dq_probe_status" -eq 0
)
[ $? -eq 0 ] || failed=1
(
set -e
if ! observed=$(kubectl exec deployment/board -c worker -- wget -qO- -T 3 http://board:8080); then
  printf '%s\n' 'Observation unavailable (kubectl exec failed): ✗ [DQ:performance_http]' >&2
  exit 1
fi
if ! test "$observed" = north-94; then
  printf '%s\n' 'Unexpected value, expected north-94: ✗ [DQ:performance_http]' >&2
  exit 1
fi
)
[ $? -eq 0 ] || failed=1
exit "$failed"
