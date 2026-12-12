set -euo pipefail
cd ~/quest
failed=0
set +e
(
set -e
dq_probe_output=$(mktemp)
trap 'rm -f "$dq_probe_output"' EXIT
set +e
(
set -euo pipefail
set -euo pipefail
cd ~/quest
failed=0
check() { local label=$1 expression=$2 document=$3; if ! jq -e "$expression" <<<"$document" >/dev/null 2>&1; then printf '%s\n' "$label: ✗"; failed=1; fi; }
class=$(jq -r '.class // ""' /run/dq/facts/0/ingress-target.json 2>/dev/null || true)
ingress=$(kubectl get ingress board -o json 2>/dev/null || true)
if ! test -n "$class" || ! jq -e --arg class "$class" '.spec.ingressClassName==$class' <<<"$ingress" >/dev/null 2>&1; then printf '%s\n' 'ingress/board class = supplied private class: ✗ [DQ:ingress_class]'; failed=1; fi
service=$(kubectl get service board -o json 2>/dev/null || true)
if ! python3 -I - /dev/fd/3 /dev/fd/4 3<<<"$ingress" 4<<<"$service" <<'DQ_INGRESS_ROUTE'
import sys

def _dq_read_argument(value):
    if not value.startswith('/dev/fd/'):
        return value
    with open(value, encoding='utf-8', newline='') as source:
        return source.read().removesuffix('\n')

sys.argv = [_dq_read_argument(value) for value in sys.argv]

import json,sys
try:
    ingress=json.loads(sys.argv[1]);service=json.loads(sys.argv[2])
    rules=[r for r in ingress['spec']['rules'] if r.get('host')=='station.internal']
    paths=[p for rule in rules for p in rule.get('http',{}).get('paths',[])]
except (ValueError,KeyError,TypeError,AttributeError):rules=[];paths=[];service={}
failed=False

def good_backend(path):
    try:
        backend=path['backend']['service']
        if backend['name']!='board':return False
        port=backend['port']
        if set(port)=={'number'}:return port['number']==8080
        if set(port)=={'name'}:
            matches=[p for p in service['spec']['ports'] if p.get('name')==port['name'] and p.get('protocol','TCP')=='TCP']
            return len(matches)==1 and matches[0]['port']==8080
    except (ValueError,KeyError,TypeError,AttributeError):pass
    return False
checks=[('host',bool(rules)),('path',any(p.get('path')=='/' for p in paths)),('path_type',any(p.get('path')=='/' and p.get('pathType')=='Prefix' for p in paths)),('backend',bool(paths) and all(good_backend(p) for p in paths))]
for marker,ok in checks:
    if not ok:failed=True;print('ingress/board route contract: ✗ [DQ:'+marker+']')
sys.exit(failed)
DQ_INGRESS_ROUTE
then failed=1; fi
exit "$failed"
) >"$dq_probe_output" 2>/dev/null
dq_probe_status=$?
set -e
cat "$dq_probe_output"
if [ "$dq_probe_status" -ne 0 ] && ! grep -Eq '\[DQ:[a-z0-9_]+\]' "$dq_probe_output"; then
printf '%s\n' 'Current inputs could not verify this objective: ✗ [DQ:probe_0_0]'
fi
rm -f "$dq_probe_output"
trap - EXIT
test "$dq_probe_status" -eq 0
)
[ $? -eq 0 ] || failed=1
(
set -e
set -euo pipefail
cd ~/quest
if ! url=$(jq -er '.url // empty' /run/dq/facts/0/ingress-target.json 2>/dev/null) ||
   [[ ! $url =~ ^http://[a-zA-Z0-9.-]+:8000$ ]]; then
  printf '%s\n' 'Private controller URL unavailable: ✗ [DQ:host_probe]'
  exit 1
fi
if ! body=$(timeout 4s kubectl exec --pod-running-timeout=2s deployment/client -- wget -qO- -T 3 --header='Host: station.internal' "$url" 2>/dev/null); then
  printf '%s\n' 'Matching Host probe unavailable: ✗ [DQ:host_probe]'
  exit 1
fi
if ! test "$body" = north-107; then
  printf '%s\n' 'Unexpected matching Host response: ✗ [DQ:http]'
  exit 1
fi

)
[ $? -eq 0 ] || failed=1
(
set -e
set -euo pipefail
cd ~/quest
if ! url=$(jq -er '.url // empty' /run/dq/facts/0/ingress-target.json 2>/dev/null) ||
   [[ ! $url =~ ^http://[a-zA-Z0-9.-]+:8000$ ]]; then
  printf '%s\n' 'Private controller URL unavailable: ✗ [DQ:host_probe]'
  exit 1
fi
# Preserve the final CRLF in command substitution with a trailing dot on success.
host=${url#http://}
host=${host%:8000}
if ! response=$(printf 'GET / HTTP/1.1\r\nHost: wrong.station.internal\r\nConnection: close\r\n\r\n' |
    timeout 4s kubectl exec -i --pod-running-timeout=2s deployment/client -- nc -w 3 "$host" 8000 2>/dev/null && printf .) ||
   [[ $response != *$'\r\n\r\n'* || ! ${response%%$'\r\n'*} =~ ^HTTP/1\.[01][[:blank:]]([0-9]{3})[[:blank:]] ]]; then
  printf '%s\n' 'HTTP status for the unrelated Host unavailable: ✗ [DQ:host_probe]'
  exit 1
fi
case "${BASH_REMATCH[1]}" in
  403|404|421) ;;
  *) printf '%s\n' 'Expected HTTP rejection of the unrelated Host: ✗ [DQ:wrong]'; exit 1 ;;
esac

)
[ $? -eq 0 ] || failed=1
exit "$failed"
