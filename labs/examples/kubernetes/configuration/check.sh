#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
python3 ../short.py check
ns=lab-configuration
kubectl -n "$ns" wait --for=condition=Ready pod/reader --timeout=90s
kubectl -n "$ns" patch configmap settings --type merge -p '{"data":{"message":"second"}}'
initial=$(kubectl -n "$ns" exec reader -- printenv MESSAGE)
test "$initial" = first
for _ in $(seq 1 100); do
 if value=$(kubectl -n "$ns" exec reader -- cat /settings/message) && test "$value" = second; then
   current=$(kubectl -n "$ns" exec reader -- printenv MESSAGE)
   test "$current" = first
   echo 'Volume updated; existing process environment stayed first.'
   exit 0
 fi
 sleep 2
done
exit 1
