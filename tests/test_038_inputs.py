"""The role override advertised in the briefing exists in a fresh bay."""

import os
import shutil
import subprocess
import sys

import pytest

import yaml

from devops_quests.catalog import ROOT


def test_038_supplies_an_empty_inventory_override_without_the_answer(tmp_path):
    quest = tmp_path / 'quest'
    quest.mkdir()
    result = subprocess.run(
        ['bash', str(ROOT / 'quests/038/setup-0.sh')], cwd=quest,
        env={**os.environ, 'HOME': str(tmp_path)}, text=True, capture_output=True,
    )
    assert result.returncode == 0, result.stderr
    assert yaml.safe_load((quest / 'group_vars/fleet.yml').read_text()) == {}
    assert yaml.safe_load((quest / 'roles/station/defaults/main.yml').read_text()) == {
        'route': 'retired', 'platform': 'shared',
    }


@pytest.mark.skipif(not shutil.which('ansible-playbook'), reason='Requires the Ansible executable')
@pytest.mark.parametrize(
    'group_vars,inventory_vars,app2_vars,expected',
    [
        ('route: north\n', '', '', True),
        ('{}\n', '', '', False),
        ('route: north\nplatform: shared\n', '', '', False),
        ('{}\n', '\n[fleet:vars]\nroute=north\n', '', True),
        ('route: north\n', '', 'route=retired', False),
        ('route: north\n', '', 'platform=shared', False),
    ],
    ids=['group-vars', 'unfixed', 'platform-override', 'inventory-vars', 'stale-app2', 'pinned-app2'],
)
def test_038_replays_saved_override_and_inherits_platform(tmp_path, group_vars, inventory_vars, app2_vars, expected):
    quest = tmp_path / 'quest'
    quest.mkdir()
    env = {**os.environ, 'HOME': str(tmp_path), 'PYTHONPATH': str(ROOT)}
    subprocess.run(['bash', str(ROOT / 'quests/038/setup-0.sh')], cwd=quest, env=env, check=True)
    (quest / 'group_vars/fleet.yml').write_text(group_vars)
    (quest / 'inventory.ini').write_text(
        '[fleet]\napp1 ansible_host=app1.invalid ansible_port=2222 ansible_user=root\n'
        f'app2 ansible_host=app2.invalid ansible_port=2222 ansible_user=root {app2_vars}\n'
        'app3 ansible_host=app3.invalid ansible_port=2222 ansible_user=root\n'
        + inventory_vars
    )
    before = {path: path.read_bytes() for path in quest.rglob('*') if path.is_file()}
    stage = yaml.safe_load((ROOT / 'quests/038/quest.yaml').read_text())['stages'][0]
    code = stage['objectives'][2]['check'].split("<<'DQ_REPLAY'\n", 1)[1].split('\nDQ_REPLAY', 1)[0]
    result = subprocess.run(
        [sys.executable, '-c', code], cwd=quest, env=env, capture_output=True, text=True, timeout=25,
    )
    assert (result.returncode == 0) is expected, result.stderr
    assert {path: path.read_bytes() for path in quest.rglob('*') if path.is_file()} == before
    assert list(tmp_path.iterdir()) == [quest]
