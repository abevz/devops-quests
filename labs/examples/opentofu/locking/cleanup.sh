#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
tofu destroy -auto-approve -input=false
rm -f -- first.log competing.log lock-ready
