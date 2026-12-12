#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
export ANSIBLE_CONFIG="$HOME/lab/ansible.cfg"
ap() { ansible-playbook -i "$HOME/lab/inventory.ini" "$@"; }
head -1 secret.yaml | grep '\$ANSIBLE_VAULT'
if grep -q demo-only-value secret.yaml run.log; then
  echo "Plaintext training value found in the encrypted file or run log" >&2
  exit 1
else
  test "$?" -eq 1
fi
if ap playbook.yaml > missing-key.log 2>&1; then echo 'Expected decryption failure'; exit 1; fi
ansible-vault view secret.yaml --vault-password-file .vault-password | grep demo-only-value >/dev/null
