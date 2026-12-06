"""A fleet check must compare the whole file, not trust line-delimited fields."""

import os
import subprocess

import pytest

from devops_quests.catalog import ROOT


@pytest.mark.parametrize(
    ("number", "stage", "expected"),
    [(2, 0, "north-ready"), (10, 0, "release-10"), (20, 1, "release-20"), (63, 0, "stable-63")],
)
def test_multiline_banner_cannot_forge_content_or_mode(tmp_path, number, stage, expected):
    quest = tmp_path / "quest"
    quest.mkdir()
    message = tmp_path / "message"
    message.write_text(expected + "\n644\nchecked\n")
    message.chmod(0o600)
    marker = tmp_path / "marker"
    marker.write_text("wrong\n")
    binary = tmp_path / "bin"
    binary.mkdir()
    commands = {
        "ssh": r'''#!/bin/bash
script=${@: -1}
script=${script//\/srv\/site\/recovery-checked/$TEST_MARKER}
script=${script//\/srv\/site\/message/$TEST_MESSAGE}
exec bash -c "$script"
''',
        "curl": '#!/bin/sh\nprintf "%s\\n" "$TEST_EXPECTED"\n',
        "ansible-playbook": '#!/bin/sh\nfor n in 1 2 3; do echo "app$n : changed=0 failed=0"; done\n',
    }
    for name, contents in commands.items():
        path = binary / name
        path.write_text(contents)
        path.chmod(0o755)
    result = subprocess.run(
        ["bash", str(ROOT / f"quests/{number:03}/check-{stage}.sh")],
        env={**os.environ, "HOME": str(tmp_path), "DQ_NAMESPACE": "dq-test", "PATH": str(binary) + ":" + os.environ["PATH"], "TEST_MESSAGE": str(message), "TEST_MARKER": str(marker), "TEST_EXPECTED": expected},
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode != 0
    for n in (1, 2, 3):
        if number == 63:
            assert (
                f"Host app{n} /srv/site/message: content = {expected} : ✗ [DQ:content_{n}]"
                in result.stdout
            )
            assert (
                f"Host app{n} /srv/site/message: mode = 644 : ✗ [DQ:mode_{n}]"
                in result.stdout
            )
        else:
            content = "standby" if number == 2 and n == 3 else expected
            assert f"app{n}-test /srv/site/message = {content}: ✗" in result.stdout
            assert f"app{n}-test /srv/site/message mode = 644: ✗" in result.stdout
