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
ssh -n -o BatchMode=yes -p 2222 root@app1-"${DQ_NAMESPACE#dq-}" 'test "$(cat /srv/site/role.txt)" = north:shared'
)
dq_condition_rc=$?
if [ "$dq_condition_rc" -ne 0 ]; then
printf '%s\n' 'On app1, /srv/site/role.txt contains north:shared : ✗ [DQ:content_1]'
dq_group_failed=1
fi
(
set -e
ssh -n -o BatchMode=yes -p 2222 root@app2-"${DQ_NAMESPACE#dq-}" 'test "$(cat /srv/site/role.txt)" = north:shared'
)
dq_condition_rc=$?
if [ "$dq_condition_rc" -ne 0 ]; then
printf '%s\n' 'On app2, /srv/site/role.txt contains north:shared : ✗ [DQ:content_2]'
dq_group_failed=1
fi
(
set -e
ssh -n -o BatchMode=yes -p 2222 root@app3-"${DQ_NAMESPACE#dq-}" 'test "$(cat /srv/site/role.txt)" = north:shared'
)
dq_condition_rc=$?
if [ "$dq_condition_rc" -ne 0 ]; then
printf '%s\n' 'On app3, /srv/site/role.txt contains north:shared : ✗ [DQ:content_3]'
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
python3 - <<'PY'
import yaml
assert yaml.safe_load(open('roles/station/defaults/main.yml'))=={'route':'retired','platform':'shared'}
PY
) >"$dq_probe_output" 2>/dev/null
dq_probe_status=$?
set -e
cat "$dq_probe_output"
if [ "$dq_probe_status" -ne 0 ] && ! grep -Eq '\[DQ:[a-z0-9_]+\]' "$dq_probe_output"; then
printf '%s\n' 'Current inputs could not verify this objective: ✗ [DQ:probe_0_1]'
fi
rm -f "$dq_probe_output"
trap - EXIT
test "$dq_probe_status" -eq 0
)
[ $? -eq 0 ] || failed=1
(
set -e
dq_probe_output=$(mktemp)
trap 'rm -f "$dq_probe_output"' EXIT
set +e
(
set -euo pipefail
python3 -I - <<'DQ_REPLAY'
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import yaml
from dq_check import ansible_recap

with tempfile.TemporaryDirectory(prefix='dq-role-', dir=Path.home()) as folder:
    root = Path(folder)
    for name in ('roles', 'group_vars', 'host_vars'):
        source = Path(name)
        if name == 'roles' or source.exists():
            if source.is_dir():
                shutil.copytree(source, root / name)
            else:
                shutil.copyfile(source, root / name)

    inventory = Path('inventory.ini').read_text()
    fleet = ('app1', 'app2', 'app3')
    host_line = r'^([ \t]*app[123])(?=[ \t]|$)([^\n]*)'

    def local_host(match):
        other_vars = re.sub(
            r"""[ \t]+ansible_(?:host|port|user|connection|python_interpreter)=(?:"[^"]*"|'[^']*'|\S+)""",
            '', match[2],
        )
        return match[1] + ' ansible_connection=local ansible_python_interpreter=/usr/bin/python3' + other_vars

    inventory, hosts = re.subn(host_line, local_host, inventory, flags=re.MULTILINE)
    assert hosts
    (root / 'inventory.ini').write_text(inventory)
    (root / 'rollout.yml').write_text(Path('rollout.yml').read_text())

    report = root / '{{ inventory_hostname }}.txt'
    project_yaml = [root / 'rollout.yml', *sorted((root / 'roles').rglob('*.yml')),
                    *sorted((root / 'roles').rglob('*.yaml'))]
    for path in project_yaml:
        text = path.read_text()
        path.write_text(text.replace('/srv/site/role.txt', str(report)))

    config = root / 'ansible.cfg'
    config.write_text('[defaults]\n')
    env = dict(os.environ, HOME=folder, ANSIBLE_CONFIG=str(config), ANSIBLE_NOCOLOR='1',
               ANSIBLE_SSH_EXECUTABLE='/bin/false')
    deadline = time.monotonic() + 20

    def replay(expected):
        remaining = deadline - time.monotonic()
        assert remaining > 0
        result = subprocess.run(
            ['ansible-playbook', '-i', 'inventory.ini', '-l', ','.join(fleet), 'rollout.yml',
             '-e', '{"ansible_become":false}'],
            cwd=root, env=env, capture_output=True, text=True, check=True, timeout=remaining,
        )
        recaps = ansible_recap(result.stdout)
        for host in fleet:
            recap = recaps[host]
            assert recap['failed'] == recap['unreachable'] == 0
            output = root / f'{host}.txt'
            assert output.read_text().rstrip('\n') == expected
            output.unlink()

    replay('north:shared')
    platform = 'probe-' + secrets.token_hex(4)
    defaults = root / 'roles/station/defaults/main.yml'
    defaults.write_text(yaml.safe_dump({'route': 'retired', 'platform': platform}))
    replay(f'north:{platform}')
DQ_REPLAY
) >"$dq_probe_output" 2>/dev/null
dq_probe_status=$?
set -e
cat "$dq_probe_output"
if [ "$dq_probe_status" -ne 0 ] && ! grep -Eq '\[DQ:[a-z0-9_]+\]' "$dq_probe_output"; then
printf '%s\n' 'The playbook does not reproduce the route override with inherited role defaults: ✗ [DQ:probe_0_2]'
fi
rm -f "$dq_probe_output"
trap - EXIT
test "$dq_probe_status" -eq 0
)
[ $? -eq 0 ] || failed=1
exit "$failed"
