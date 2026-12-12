#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
python3 ../short.py run
ns=lab-probes
kubectl -n "$ns" wait --for=jsonpath='{.status.phase}'=Running pod/probe --timeout=90s
kubectl -n "$ns" get pod probe
