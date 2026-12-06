"""The outcome check follows supplied route data without inspecting loop syntax."""

import json
import os
import shutil
import subprocess
import sys

import pytest
import yaml

from devops_quests.catalog import ROOT


def goals():
    quest = yaml.safe_load((ROOT / 'quests/015/quest.yaml').read_text())
    return quest['stages'][0]['objectives']


@pytest.mark.parametrize('fault', [None, 'app1-mode', 'app2-mode', 'app3-missing'])
@pytest.mark.parametrize('routes,existing,expected', [
    (['north', 'south', 'east'], [], False),
    (['north', 'south', 'east'], ['north', 'south', 'east'], True),
    (['north', 'south', 'east', 'west'], ['north', 'south', 'east'], False),
    (['north', 'south', 'east', 'west'], ['north', 'south', 'east', 'west'], True),
    (['north'], ['north'], False),
    ([], [], False),
    (['../../escape'], [], False),
])
def test_015_checks_current_list_on_every_host(tmp_path, routes, existing, expected, fault):
    home = tmp_path / 'home'
    quest = home / 'quest'
    quest.mkdir(parents=True)
    (quest / 'routes.yml').write_text(json.dumps({'routes': routes}))
    hosts = tmp_path / 'hosts'
    for host in ('app1', 'app2', 'app3'):
        (hosts / host).mkdir(parents=True)
        for route in existing:
            (hosts / host / route).mkdir(mode=0o750)
    if fault and existing:
        host, kind = fault.split('-')
        path = hosts / host / existing[0]
        if kind == 'missing':
            path.rmdir()
        else:
            path.chmod(0o700)
        expected = False
    binaries = tmp_path / 'bin'
    binaries.mkdir()
    ssh = binaries / 'ssh'
    ssh.write_text(f'#!{sys.executable}\n'
                   'import os,subprocess,sys\n'
                   "host = sys.argv[-2].removeprefix('root@').split('-')[0]\n"
                   "script = sys.argv[-1].replace('/srv/routes/', os.environ['DQ_TEST_HOSTS'] + '/' + host + '/')\n"
                   "raise SystemExit(subprocess.call(['bash', '-c', script]))\n")
    ssh.chmod(0o755)
    result = subprocess.run(
        ['bash', '-ec', goals()[0]['check']], cwd=quest, text=True, capture_output=True,
        env={**os.environ, 'HOME': str(home), 'DQ_NAMESPACE': 'dq-fixture',
             'DQ_TEST_HOSTS': str(hosts), 'PATH': str(binaries) + ':' + os.environ['PATH']},
    )
    assert (result.returncode == 0) == expected, result.stdout + result.stderr
    if not expected:
        assert '[DQ:' in result.stdout

@pytest.mark.skipif(not shutil.which('ansible-playbook'), reason='Requires the Ansible executable')
@pytest.mark.parametrize('variant', ['loop', 'unfixed', 'hardcoded'])
def test_015_replays_playbook_with_an_additional_route(tmp_path, variant):
    source = (ROOT / 'solutions/015/0.sh').read_text()
    play = yaml.safe_load(source.split("<<'DQ_ASSET'\n")[1].split('\nDQ_ASSET')[0])
    task = play[0]['tasks'][0]
    if variant == 'unfixed':
        del task['loop']
    elif variant == 'hardcoded':
        task['loop'] = ['north', 'south', 'east']
    path = tmp_path / 'rollout.yml'
    original = yaml.safe_dump(play)
    path.write_text(original)
    # The workstation installs dq_check in its isolated Python. Use the same
    # source module for this host-side run of the embedded probe.
    code = goals()[1]['check'].split("<<'DQ_PY'\n")[1].split('\nDQ_PY')[0]
    result = subprocess.run(
        [sys.executable, '-c', code], cwd=tmp_path, text=True, capture_output=True,
        env={**os.environ, 'PYTHONPATH': str(ROOT), 'HOME': str(tmp_path)}, timeout=25,
    )
    assert (result.returncode == 0) == (variant == 'loop'), result.stderr
    assert path.read_text() == original
    assert list(tmp_path.iterdir()) == [path]
