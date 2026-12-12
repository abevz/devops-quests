#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
python3 ../short.py check
kubectl -n "$DQ_NAMESPACE" wait --for=condition=Complete job/lab-sync-preflight --timeout=90s
kubectl -n "$DQ_NAMESPACE" rollout status deployment/lab-sync-web --timeout=90s
kubectl -n "$DQ_NAMESPACE" get job/lab-sync-preflight configmap/lab-sync-settings deployment/lab-sync-web service/lab-sync-web -o json | python3 -c '
import json,datetime,sys
objects={o["kind"]:o for o in json.load(sys.stdin)["items"]}
def dt(s):return datetime.datetime.fromisoformat(s.replace("Z","+00:00"))
completed = dt(objects["Job"]["status"]["completionTime"])
config, deployment, service = (
    dt(objects[kind]["metadata"]["creationTimestamp"])
    for kind in ("ConfigMap", "Deployment", "Service")
)
if not completed <= config <= deployment <= service:
    raise SystemExit("Timestamps contradict the expected PreSync and Sync wave order.")
print("Timestamps are consistent with PreSync → ConfigMap → Deployment → Service.")
'
