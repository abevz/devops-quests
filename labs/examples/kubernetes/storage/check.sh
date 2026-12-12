#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
python3 ../short.py check
ns=lab-storage
kubectl -n "$ns" wait --for=condition=Ready pod/writer --timeout=90s
claim=$(kubectl -n "$ns" get pvc data -o jsonpath='{.metadata.uid}')
test -n "$claim"
kubectl -n "$ns" exec writer -- sh -c 'echo preserved-volume > /data/marker'
python3 ../short.py remove-writer
python3 ../short.py writer
kubectl -n "$ns" wait --for=condition=Ready pod/writer --timeout=90s
current=$(kubectl -n "$ns" get pvc data -o jsonpath='{.metadata.uid}')
test "$current" = "$claim"
marker=$(kubectl -n "$ns" exec writer -- cat /data/marker)
test "$marker" = preserved-volume
kubectl -n "$ns" get pvc,pod
echo 'A new Pod mounted the same persistent bytes.'
