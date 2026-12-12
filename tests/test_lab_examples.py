"""Run Lab checks with local command output, without contacting any sandbox."""

import json
import os
import shutil
import subprocess

import pytest

from devops_quests.catalog import ROOT


def run_check(tmp_path, example, commands):
    script = tmp_path / "check.sh"
    shutil.copyfile(ROOT / "labs/examples" / example / "check.sh", script)
    for name, body in commands.items():
        tool = tmp_path / name
        tool.write_text("#!/bin/bash\n" + body + "\n")
        tool.chmod(0o755)
    return subprocess.run(
        ["bash", script],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=10,
        env={"HOME": str(tmp_path), "PATH": f"{tmp_path}:{os.environ['PATH']}"},
    )


@pytest.mark.parametrize("lab", ["rolling", "handlers", "reuse", "vault"])
@pytest.mark.parametrize("bad", [False, True])
def test_ansible_forbidden_output(tmp_path, lab, bad):
    (tmp_path / "first.log").write_text("RUNNING HANDLER [apply configuration]\n")
    (tmp_path / "secret.yaml").write_text("$ANSIBLE_VAULT\n")
    (tmp_path / "run.log").write_text("demo-only-value\n" if bad else "ok\n")
    play = {
        "rolling": "echo 'app2 failed=1'\n"
        + ("echo 'begin app3'\n" if bad else "")
        + "exit 2",
        "handlers": ("echo 'RUNNING HANDLER [apply configuration]'\n" if bad else "")
        + "echo changed=0",
        "reuse": '[[ "$*" != *dynamic* ]] || echo "included: $PWD/tasks.yaml for app1"\n'
        + ("" if bad else '[[ "$*" == *static* ]] || exit 0\n')
        + """echo '"msg": "reusable-task-ran"'""",
        "vault": "exit 2",
    }
    result = run_check(
        tmp_path,
        f"ansible/{lab}",
        {
            "ansible-playbook": play[lab],
            "ansible-vault": "echo demo-only-value",
        },
    )
    assert result.returncode == int(bad), result.stdout + result.stderr


@pytest.mark.parametrize("leak", [False, True])
def test_vault_rejects_plaintext_or_missing_log(tmp_path, leak):
    (tmp_path / "secret.yaml").write_text(
        "$ANSIBLE_VAULT\n" + ("demo-only-value\n" if leak else "")
    )
    if leak:
        (tmp_path / "run.log").write_text("ok\n")
    result = run_check(
        tmp_path,
        "ansible/vault",
        {
            "ansible-playbook": "exit 2",
            "ansible-vault": "echo demo-only-value",
        },
    )
    assert result.returncode != 0


@pytest.mark.parametrize(
    "times,valid",
    [
        ((1, 2, 3, 4), True),
        ((1, 1, 1, 1), True),
        ((3, 4, 1, 2), False),
        ((2, 1, 3, 4), False),
        ((1, 2, 4, 3), False),
    ],
)
def test_sync_wave_timestamps(tmp_path, times, valid):
    from test_dq108_short_labs import Workstation

    lab = Workstation(tmp_path, "gitops")
    lab.call("sync", "run")
    result = lab.call("sync", "check", valid, TIMES=json.dumps(times))
    if not valid:
        assert "Timestamps contradict" in result.stderr
    if len(set(times)) == 1:
        assert "consistent with" in result.stdout
