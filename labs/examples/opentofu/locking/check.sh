#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
grep -F 'Error acquiring the state lock' competing.log
grep -F 'OperationTypeApply' competing.log
tofu plan -lock-timeout=1s -detailed-exitcode
