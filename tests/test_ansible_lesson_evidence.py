"""Exercise the shipped short Labs, localized examples and quest predicates offline."""

import os
import re
import shutil
import subprocess
import sys

import pytest

from devops_quests.catalog import ROOT, Catalog

LABS = ROOT / "labs/examples/ansible"
LANGUAGES = ("en", "ru", "pl", "es", "de")


@pytest.fixture(scope="module")
def catalog():
    return Catalog()


def tool(home, name, body):
    path = home / name
    path.write_text("#!/bin/bash\nset -eu\n" + body + "\n")
    path.chmod(0o700)


def run(home, *args, **env):
    return subprocess.run(
        ["bash", *args],
        cwd=home,
        env={
            "HOME": str(home),
            "PATH": f"{home}:{os.environ['PATH']}",
            "DQ_NAMESPACE": "dq-test",
            "LC_ALL": "C.UTF-8",
            **env,
        },
        text=True,
        capture_output=True,
        timeout=45,
    )


@pytest.mark.parametrize(
    "lab,artifacts",
    [
        ("inventory", "run.log limited.log"),
        ("idempotency", "first.log second.log check.log"),
        ("variables", "run.log override.log"),
        ("templates", "run.log repeat.log changed.log"),
        ("failures", "rescued.log unhandled.log"),
        ("handlers", "first.log repeat.log"),
        ("rolling", "success.log delegate.log failure.log"),
        ("reuse", "all.log static.log dynamic.log"),
        ("vault", ".vault-password secret.yaml run.log missing-key.log"),
        ("diagnosis", "undefined.log fixed.log assertion.log"),
    ],
)
def test_cleanup_preserves_learner_files(tmp_path, lab, artifacts):
    example = shutil.copytree(LABS / lab, tmp_path / lab)
    tool(tmp_path, "ansible", "exit 0")
    for name in ("notes.log", "notes.out", "notes.txt"):
        (example / name).write_bytes(b"keep")
    original = {p.name: p.read_bytes() for p in example.iterdir() if p.is_file()}
    for files in (artifacts.split(), artifacts.split()[:1], []):
        for name in files:
            (example / name).touch()
        result = run(tmp_path, example / "cleanup.sh")
        assert result.returncode == 0, result.stderr
        assert {
            p.name: p.read_bytes() for p in example.iterdir() if p.is_file()
        } == original


@pytest.mark.parametrize(
    "dynamic,ok",
    [
        ('echo "included: $PWD/tasks.yaml for app1"', True),
        ("exit 0", False),
        ("echo 'app1 : ok=0 changed=0'", False),
        ('echo "included: $PWD/tasks.yaml for app2"', False),
        ('echo "included: $PWD/other.yaml for app1"', False),
        ('echo "included: $PWD/tasks.yaml for app1"; exit 7', False),
    ],
)
def test_include_must_run(tmp_path, dynamic, ok):
    example = shutil.copytree(LABS / "reuse", tmp_path / "reuse")
    tool(
        tmp_path,
        "ansible-playbook",
        """
if [[ $* == *static* ]]; then
    echo '"msg": "reusable-task-ran"'
    exit 0
fi
"""
        + dynamic,
    )
    result = run(tmp_path, example / "check.sh")
    assert (result.returncode == 0) == ok, result.stdout + result.stderr


@pytest.mark.skipif(not shutil.which("ansible-playbook"), reason="needs Ansible Core")
@pytest.mark.parametrize(
    "port",
    [
        None,
        "9090",
        "{{ listen_port if listen_port | int == 8080 else 90900 }}",
        "missing",
    ],
)
def test_template_reads_back_both_ports(tmp_path, port):
    # Local inventory and a private target path, never a workstation or SSH.
    lab = tmp_path / "lab"
    example = shutil.copytree(LABS / "templates", lab / "templates")
    (lab / "ansible.cfg").write_text("[defaults]\n")
    (lab / "inventory.ini").write_text(
        f"app1 ansible_connection=local ansible_python_interpreter={sys.executable}\n"
    )
    play = example / "playbook.yaml"
    play.write_text(
        play.read_text().replace("/tmp/lab-template.conf", str(lab / "out"))
    )
    if port:
        (example / "settings.j2").write_text(
            "feature=health\n" if port == "missing" else f"port={port}\n"
        )
    initial = run(tmp_path, example / "run.sh")
    assert initial.returncode == 0, initial.stdout + initial.stderr
    result = run(tmp_path, example / "check.sh")
    assert (result.returncode == 0) == (port is None), result.stdout + result.stderr
    if port is None:
        assert (lab / "out").read_text().splitlines()[0] == "port=9090"


def section(catalog, language, lesson, anchor):
    text = catalog.guide(lesson)["content"][language]
    return text.split("{#" + anchor + "}", 1)[1].split("\n#", 1)[0]


@pytest.mark.parametrize("language", LANGUAGES)
def test_diagnostic_entry_points(catalog, language):
    inspect = section(catalog, language, "ansible-12", "inspection-evidence")
    assert inspect.index("--list-tasks --tags inspect") < inspect.index(
        "--tags inspect rollout.yml > inspection.log"
    )
    assert inspect.index("> inspection.log") < inspect.index("echo $?")
    for term in (
        "copy",
        "stat",
        "app1",
        "app2",
        "app3",
        "changed=0",
        "unreachable=0",
        "failed=0",
        "banner.txt",
    ):
        assert term in inspect
    preview = section(
        catalog, language, "ansible-4", "preview-every-host-predicts-changes-and-skips"
    )
    assert preview.count("> check.log") == 1
    assert "`ansible-playbook --check --diff rollout.yml`" in preview
    assert "changed=0" in preview
    handlers = section(catalog, language, "ansible-10", "reload-live-banner")
    assert all(
        term in handlers for term in ("changed=0", "HTTP", "SSH", "dq-service reload")
    )
    diagnosis = catalog.guide("ansible")["content"][language]
    assert diagnosis.index("bash run.sh") < diagnosis.index("cat undefined.log")
    assert diagnosis.index("cat undefined.log") < diagnosis.index("bash check.sh")
    assert diagnosis.index("bash check.sh") < diagnosis.index(
        "cat fixed.log assert.yaml assertion.log"
    )


@pytest.mark.parametrize(
    "case,ok",
    [
        ("safe", True),
        ("empty", False),
        ("missing", False),
        ("leak", False),
        ("directory", False),
        ("read_error", False),
    ],
)
def test_log_guard_in_lesson_and_objective(catalog, tmp_path, case, ok):
    log = tmp_path / "deployment.log"
    value = "game-station-secret-69"
    (tmp_path / "credentials.yml").write_text(f"station_token: {value}\n")
    if case == "directory":
        log.mkdir()
    elif case != "missing":
        log.write_text({"leak": value, "empty": ""}.get(case, "redacted"))
    if case == "read_error":
        tool(tmp_path, "grep", "exit 2")
    goal = catalog.quests[69]["stages"][0]["objectives"][0]["check"]
    result = run(tmp_path, "-c", "set -euo pipefail\n" + goal)
    assert (result.returncode == 0) == ok, result.stdout + result.stderr
    assert value not in result.stdout + result.stderr
    if not ok:
        assert "[DQ:redaction]" in result.stdout

    label, status = {"safe": ("CLEAN", 0), "leak": ("LEAK", 1)}.get(case, ("ERROR", 2))
    for language in LANGUAGES:
        explanation = section(
            catalog, language, "ansible-13", "private-delivery-exact-token-in-log"
        )
        for name, code in (("CLEAN", 0), ("LEAK", 1), ("ERROR", 2)):
            assert f"`{name}` ({code})" in explanation
        (command,) = [c for c in re.findall(r"`([^`]+)`", explanation) if "grep " in c]
        result = run(tmp_path, "-c", "set -euo pipefail\n" + command)
        assert result.returncode == status
        assert result.stdout == label + "\n"
        assert value not in result.stderr
        # The command must return control to the student, including on errors.
        terminal = run(
            tmp_path,
            "--noprofile",
            "--norc",
            "-i",
            "-c",
            command + '\necho "still-open:$?"',
        )
        assert terminal.returncode == 0
        assert terminal.stdout == f"{label}\nstill-open:{status}\n"
        assert value not in terminal.stderr


@pytest.mark.parametrize("language", LANGUAGES)
def test_ssh_arguments_and_private_comparison(catalog, tmp_path, language):
    # Join arguments as OpenSSH does, then let a second shell parse the result.
    tool(
        tmp_path,
        "ssh",
        """
while [[ "$1" != root@* ]]; do shift; done
[[ $1 == root@app[123]-test ]]
shift
stat() { [[ $# == 3 && $1 == -c && $2 == '%a %u %g' && $3 == /srv/site/reader.token ]]; }
cat() { [[ $# == 1 && $1 == "$FILE" ]] || return 7; echo "$VALUE"; return "$RC"; }
eval "$*"
""",
    )
    for n in range(1, 4):
        mode = section(
            catalog, language, "ansible-13", f"private-artifact-app{n}-token-mode"
        )
        (command,) = re.findall(r"`(ssh [^`]+)`", mode)
        assert run(tmp_path, "-c", command).returncode == 0
        for anchor, key, file in [
            (f"private-delivery-host-{n}-content", "station_token", "station-token"),
            (f"private-artifact-app{n}-token", "reader_token", "reader.token"),
        ]:
            text = section(catalog, language, "ansible-13", anchor)
            (command,) = [c for c in re.findall(r"`([^`]+)`", text) if "ssh " in c]
            assert f"root@app{n}-" in command
            (tmp_path / "credentials.yml").write_text(f"{key}: sample-value\n")
            for value, rc, expected in [
                ("sample-value", 0, 0),
                ("old-value", 0, 1),
                ("sample-value", 7, 2),
            ]:
                result = run(
                    tmp_path,
                    "-c",
                    command,
                    FILE="/srv/site/" + file,
                    VALUE=value,
                    RC=str(rc),
                )
                assert result.returncode == expected, result.stderr
                assert not result.stdout and value not in result.stderr


@pytest.mark.parametrize("level", [69, 89])
def test_credential_read_errors_fail_even_with_matching_output(
    catalog, tmp_path, level
):
    goal = catalog.quests[level]["stages"][0]["objectives"][1]["check"]
    if level == 69:
        # Only the retained SSH group. The subsequent probe needs the actual fleet.
        goal = goal.split("<<'DQ_LEGACY_069'\n", 1)[1].split("\nDQ_LEGACY_069")[0]
    value = "game-station-secret-69" if level == 69 else "game-only-reader"
    tool(tmp_path, "cat", 'echo "$VALUE"; exit "$RC"')
    tool(tmp_path, "ssh", 'bash -c "${!#}"')
    for output, code, ok in [
        (value, 0, True),
        ("retired", 0, False),
        (value, 7, False),
    ]:
        result = run(
            tmp_path, "-c", "set -euo pipefail\n" + goal, VALUE=output, RC=str(code)
        )
        assert (result.returncode == 0) == ok, result.stderr
        assert value not in result.stdout + result.stderr
        if not ok:
            assert result.stdout.count("[DQ:") == 3
