#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
export ANSIBLE_CONFIG="$HOME/lab/ansible.cfg"
ap() { ansible-playbook -i "$HOME/lab/inventory.ini" "$@"; }
[ "$(grep -c 'RUNNING HANDLER.*apply configuration' first.log)" = 1 ]
ap playbook.yaml | tee repeat.log
if grep -q 'RUNNING HANDLER' repeat.log; then
  echo "Unexpected handler on the unchanged run" >&2
  exit 1
else
  test "$?" -eq 1
fi
grep -q "changed=0" repeat.log
