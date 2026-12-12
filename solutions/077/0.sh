set -euo pipefail
cd ~/quest
pods=$(kubectl get pods -l app=board -o jsonpath='{.items[*].metadata.name}')
for pod in $pods; do
 kubectl exec "$pod" -- touch /tmp/site/ready
done
kubectl wait --for=condition=Ready pod -l app=board --timeout=60s
kubectl patch pdb board-budget --type=merge -p '{"spec":{"minAvailable":1}}'
budget_ready() {
 kubectl get pdb board-budget -o json | jq -e '.status.currentHealthy==2 and .status.disruptionsAllowed==1' >/dev/null
}
for ((remaining=30; remaining>0; remaining--)); do
 if budget_ready; then break; fi
 sleep 1
done
if (( remaining == 0 )); then
 echo 'Timed out waiting for board-budget before eviction' >&2
 exit 1
fi
pod=$(kubectl get pods -l app=board -o jsonpath='{.items[0].metadata.name}')
uid=$(kubectl get pod "$pod" -o jsonpath='{.metadata.uid}')
jq -n --arg pod "$pod" --arg ns "$DQ_NAMESPACE" --arg uid "$uid" '{apiVersion:"policy/v1",kind:"Eviction",metadata:{name:$pod,namespace:$ns},deleteOptions:{preconditions:{uid:$uid},gracePeriodSeconds:15}}' > eviction.json
kubectl create --raw "/api/v1/namespaces/$DQ_NAMESPACE/pods/$pod/eviction" -f eviction.json >/dev/null
for ((remaining=60; remaining>0; remaining--)); do
 response=$(kubectl exec deployment/client -- wget -qO- -T 3 http://board:8080)
 test "$response" = north-77
 remaining_uid=$(kubectl get pod "$pod" --ignore-not-found -o jsonpath='{.metadata.uid}')
 if test -z "$remaining_uid" && budget_ready; then break; fi
 sleep 1
done
if (( remaining == 0 )); then
 echo 'Timed out waiting for Pod removal and board-budget recovery' >&2
 exit 1
fi
kubectl rollout status deployment/board --timeout=60s
