set -euo pipefail
sed -i '/^app3 /i [standby]' inventory.ini
ssh -n -p 2222 "root@app3-${DQ_NAMESPACE#dq-}" 'printf "standby\n" > /srv/site/message && chmod 0644 /srv/site/message'
cat > rollout.yml <<'DQ_ASSET'
- name: SignalRail rollout
  hosts: relays
  gather_facts: false
  tasks:
  - name: Deliver the route message
    ansible.builtin.copy:
      dest: /srv/site/message
      content: 'north-ready

        '
      mode: '0644'
DQ_ASSET
