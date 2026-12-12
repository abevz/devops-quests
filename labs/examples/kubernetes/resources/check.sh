#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
python3 ../short.py check
kubectl -n lab-resources wait --for=condition=PodScheduled=false pod/oversized --timeout=30s
kubectl -n lab-resources wait --for=condition=Ready pod/bounded --timeout=90s
[ "$(kubectl -n lab-resources get pod bounded -o jsonpath='{.status.qosClass}')" = Burstable ]
kubectl -n lab-resources get events --field-selector reason=FailedScheduling
limits=$(kubectl -n lab-resources exec bounded -- sh -c 'cat /sys/fs/cgroup/cpu.max && cat /sys/fs/cgroup/memory.max')
printf '%s\n' "$limits"
read -r quota period <<<"$limits"
[[ "$quota" =~ ^[0-9]+$ && "$period" =~ ^[1-9][0-9]*$ ]]
(( quota * 20 == period ))
test "${limits#*$'\n'}" = 33554432
echo 'Requests govern placement; cgroup files show runtime limits.'
