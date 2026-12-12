#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
if ! cmp -s main.tf initial.tf.example; then
  echo 'Expected the initial main.tf. Save edits and run cleanup.sh and run.sh before repeating.' >&2
  exit 1
fi
before=$(cat before.out)
[[ $before =~ [^[:space:]] ]]
cp --remove-destination renamed.tf.example main.tf
tofu plan -out=move.tfplan
tofu show -json move.tfplan > plan.json
python3 -c 'import json; p=json.load(open("plan.json")); c=p["resource_changes"][0]; assert c["previous_address"]=="terraform_data.old" and c["change"]["actions"]==["no-op"]'
tofu apply -input=false move.tfplan
after=$(tofu output -raw id)
[[ $before == "$after" ]]
tofu state list | grep -Fx terraform_data.new
