#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
before=$(cat before.out)
current=$(tofu output -raw id)
if [[ ! $before =~ [^[:space:]] || $before != "$current" ]]; then
  echo 'Run run.sh to record the current release ID before checking replacement.' >&2
  exit 1
fi
tofu plan -var=release_value=v2 -out=replace.tfplan
tofu show -json replace.tfplan > plan.json
python3 -c 'import json; p=json.load(open("plan.json")); assert p["resource_changes"][0]["change"]["actions"]==["create","delete"]'
tofu apply -input=false replace.tfplan
after=$(tofu output -raw id)
[[ $after =~ [^[:space:]] && $before != "$after" ]]
