#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
export ANSIBLE_CONFIG="$HOME/lab/ansible.cfg"
ap() { ansible-playbook -i "$HOME/lab/inventory.ini" "$@"; }
ap playbook.yaml --tags static | tee static.log
grep -Fq '"msg": "reusable-task-ran"' static.log
ap playbook.yaml --tags dynamic | tee dynamic.log
grep -Fxq "included: $(pwd -P)/tasks.yaml for app1" dynamic.log
if grep -Fq '"msg": "reusable-task-ran"' dynamic.log; then
  echo "Unexpected untagged child under the dynamic include" >&2
  exit 1
else
  test "$?" -eq 1
fi
echo "An include tag selected the include itself, not its untagged child."
