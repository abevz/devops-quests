#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
export ANSIBLE_CONFIG="$HOME/lab/ansible.cfg"
ap() { ansible-playbook -i "$HOME/lab/inventory.ini" "$@"; }
ap playbook.yaml -e expected_port=8080 | tee repeat.log
grep -Fq '"msg": "verified port=8080"' repeat.log
grep -Eq '^app1 +: .*changed=0 ' repeat.log
ap playbook.yaml -e listen_port=9090 -e expected_port=9090 | tee changed.log
grep -Fq '"msg": "verified port=9090"' changed.log
