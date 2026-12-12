#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
tofu output -json names | python3 -c 'import json,sys; assert json.load(sys.stdin)=={"api":"api","worker":"worker"}'
tofu state list | tee addresses.out
grep -Fx 'module.service["api"].terraform_data.this' addresses.out
grep -Fx 'module.service["worker"].terraform_data.this' addresses.out
# A map built from keys alone can hide a wrong input in the child module.
tofu show -json | jq -e '
  [.values.root_module.child_modules[].resources[]
   | {key: .address, value: .values.input}] | from_entries == {
    "module.service[\"api\"].terraform_data.this": "api",
    "module.service[\"worker\"].terraform_data.this": "worker"
  }' >/dev/null
