"""Pasting the Ingress probes must leave the learner's interactive shell usable."""

from pathlib import Path
import subprocess

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("level", [107, 110])
@pytest.mark.parametrize("language", ["en", "ru", "pl", "es", "de"])
def test_ingress_hint_keeps_interactive_shell(tmp_path, level, language):
    hint = yaml.safe_load((ROOT / f"quests/{level}/i18n/{language}.yaml").read_text())["hints.2.text"]
    code = hint.rsplit("```sh\n", 1)[1].split("\n```", 1)[0]
    kubectl = tmp_path / "kubectl"
    kubectl.write_text("""#!/bin/bash
case "$*" in
  *" -- wget "*) echo "north-$LEVEL"; exit "$MATCH_RC" ;;
  *" -- nc "*) cat >/dev/null; printf 'HTTP/1.1 404 Not Found\\r\\n\\r\\n'; exit "$OTHER_RC" ;;
  *) exit 99 ;;
esac
""")
    kubectl.chmod(0o700)
    fact = tmp_path / "ingress-target.json"
    code = code.replace("/run/dq/facts/0/ingress-target.json", str(fact))
    for matching, other, missing in [(0, 0, False), (7, 0, False), (124, 0, False),
                                     (0, 7, False), (0, 124, False), (0, 0, level == 107)]:
        fact.write_text('{}' if missing else '{"url":"http://ingress.private.svc:8000"}')
        result = subprocess.run(
            ["/bin/bash", "--noprofile", "--norc", "-il"],
            input=code + '\nprintf "still-running=%s\\n" "$?"\nexit 0\n',
            cwd=tmp_path, capture_output=True, text=True, timeout=10,
            env={"HOME": str(tmp_path), "HISTFILE": "/dev/null", "PATH": f"{tmp_path}:/usr/bin:/bin",
                 "LEVEL": str(level), "MATCH_RC": str(matching), "OTHER_RC": str(other)},
        )
        expected = 1 if matching or missing else other
        assert result.returncode == 0 and f"still-running={expected}" in result.stdout, result.stdout
        assert ("HTTP/1.1 404" in result.stdout) == (not matching and not missing)
