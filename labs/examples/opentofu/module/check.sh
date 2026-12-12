#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
child=$(tofu console <<< 'module.api.name')
root=$(tofu output -raw name)
[[ $child == '"api"' && $root == api ]]
tofu state list | grep -Fx 'module.api.terraform_data.this'
