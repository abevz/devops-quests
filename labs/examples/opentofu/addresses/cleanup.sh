#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
if ! cmp -s main.tf initial.tf.example && ! cmp -s main.tf renamed.tf.example; then
  echo 'Unexpected main.tf. Save your edits and restore a supplied configuration before cleanup.' >&2
  exit 1
fi
tofu destroy -auto-approve -input=false
rm -f -- before.out move.tfplan plan.json
cp --remove-destination initial.tf.example main.tf
