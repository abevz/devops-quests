set -euo pipefail
cd ~/quest
failed=0
set +e
(
set -e
dq_group_failed=0
set +e
(
set -e
test "$(curl -fsS --max-time 3 http://app1-${DQ_NAMESPACE#dq-}:8080)" = north-ready
)
dq_condition_rc=$?
if [ "$dq_condition_rc" -ne 0 ]; then
printf '%s\n' 'The HTTP banner on app1:8080 returns north-ready : ✗ [DQ:http_1]'
dq_group_failed=1
fi
(
set -e
test "$(curl -fsS --max-time 3 http://app2-${DQ_NAMESPACE#dq-}:8080)" = north-ready
)
dq_condition_rc=$?
if [ "$dq_condition_rc" -ne 0 ]; then
printf '%s\n' 'The HTTP banner on app2:8080 returns north-ready : ✗ [DQ:http_2]'
dq_group_failed=1
fi
(
set -e
test "$(curl -fsS --max-time 3 http://app3-${DQ_NAMESPACE#dq-}:8080)" = north-ready
)
dq_condition_rc=$?
if [ "$dq_condition_rc" -ne 0 ]; then
printf '%s\n' 'The HTTP banner on app3:8080 returns north-ready : ✗ [DQ:http_3]'
dq_group_failed=1
fi
set -e
test "$dq_group_failed" -eq 0
)
[ $? -eq 0 ] || failed=1
(
set -e
dq_probe_output=$(mktemp)
trap 'rm -f "$dq_probe_output"' EXIT
set +e
(
set -euo pipefail
python3 -I - <<'DQ_PY'
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path
from dq_check import ansible_recap

play = Path('rollout.yml').read_text()
with tempfile.TemporaryDirectory(dir=Path.home()) as folder:
    root = Path(folder)
    (root / 'inventory.ini').write_text('[fleet]\nprobe ansible_connection=local ansible_python_interpreter=/usr/bin/python3\n')
    (root / 'ansible.cfg').write_text('[defaults]\n')
    env = dict(os.environ, HOME=folder, ANSIBLE_CONFIG=str(root / 'ansible.cfg'), ANSIBLE_NOCOLOR='1',
               PATH=folder + ':' + os.environ['PATH'])
    deadline = time.monotonic() + 20

    def replay():
        result = subprocess.run(['ansible-playbook', '-i', 'inventory.ini', 'rollout.yml',
                                 '-e', '{"ansible_connection":"local","ansible_become":false}'],
                                env=env, cwd=root, text=True, capture_output=True, check=True,
                                timeout=max(1, deadline - time.monotonic()))
        row = ansible_recap(result.stdout)['probe']
        assert row['failed'] == row['unreachable'] == 0
        return row
    message = root / 'message'
    message.write_text('probe-stale\n')
    (root / 'rollout.yml').write_text(play.replace('/srv/site/message', str(message)))
    stub = root / 'dq-service'
    stub.write_text('#!/bin/sh\nset -eu\n[ "$#" = 1 ] && [ "$1" = reload ] || exit 1\n'
                    'cp "$HOME/message" "$HOME/banner"\necho reload >> "$HOME/calls"\n')
    stub.chmod(0o700)
    replay()
    assert (root / 'banner').read_text().rstrip('\n') == 'north-ready'
    assert (root / 'calls').read_text().splitlines() == ['reload']
    assert replay()['changed'] == 0
    assert (root / 'calls').read_text().splitlines() == ['reload']
DQ_PY
) >"$dq_probe_output" 2>/dev/null
dq_probe_status=$?
set -e
cat "$dq_probe_output"
if [ "$dq_probe_status" -ne 0 ] && ! grep -Eq '\[DQ:[a-z0-9_]+\]' "$dq_probe_output"; then
  printf '%s\n' 'Verify reload on change and an unchanged second run: ✗ [DQ:probe_0_1]'
fi
test "$dq_probe_status" -eq 0
)
[ $? -eq 0 ] || failed=1
exit "$failed"
