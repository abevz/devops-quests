set -euo pipefail
cd ~/quest
if ! kubectl rollout status deployment/relay --timeout=3s >/dev/null ||
   ! kubectl get deployment relay -o json | jq -e '
     .spec.replicas > 0 and
     .status.updatedReplicas == .spec.replicas and
     .status.availableReplicas == .spec.replicas and
     any(.spec.template.spec.containers[];
       .name == "worker" and
       (.readinessProbe.httpGet | type == "object" and
         (.host // "") == "" and (.scheme // "HTTP") == "HTTP"))
   ' >/dev/null; then
  printf '%s\n' 'Relay needs an available rollout with HTTP readiness: ✗ [DQ:condition_0]' >&2
  exit 1
fi
