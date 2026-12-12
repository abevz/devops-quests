set -euo pipefail
cd ~/quest
if ! kubectl rollout status deployment/relay --timeout=3s >/dev/null 2>&1 ||
   ! release=$(timeout 4s kubectl exec deployment/relay -c worker -- printenv RELEASE 2>/dev/null); then
  printf '%s\n' 'Running relay release unavailable: ✗ [DQ:consumer_release]'
  exit 1
fi
if ! test "$release" = release-30; then
  printf '%s\n' 'Unexpected running relay release: ✗ [DQ:consumer_release]'
  exit 1
fi
if ! body=$(timeout 4s kubectl exec deployment/relay -c worker -- wget -qO- -T 3 http://relay:8080/ 2>/dev/null); then
  printf '%s\n' 'Relay Service response unavailable: ✗ [DQ:service_http]'
  exit 1
fi
if ! test "$body" = signalrail; then
  printf '%s\n' 'Unexpected relay Service response: ✗ [DQ:service_http]'
  exit 1
fi
