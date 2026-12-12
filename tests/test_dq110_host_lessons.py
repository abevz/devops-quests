"""Run the two unmatched Host examples as pasted from the localized guide."""

import re
import subprocess

import pytest

from devops_quests.catalog import Catalog


@pytest.fixture(scope="module")
def lesson():
    return Catalog().guide("kubernetes-10")["content"]


@pytest.mark.parametrize("language", ["en", "ru", "pl", "es", "de"])
@pytest.mark.parametrize("level", [107, 110])
def test_unmatched_host_example(lesson, language, level, tmp_path):
    section = lesson[language].split(f"{{#q{level}-ingress-unmatched-host}}", 1)[1].split("\n### ", 1)[0]
    assert all(term in section for term in ("HTTP 403", "404", "421", "DNS"))
    code, = re.findall(r"^```bash\n(.*?)\n```$", section, re.M | re.S)
    fact = tmp_path / "ingress-target.json"
    code = code.replace("/run/dq/facts/0/ingress-target.json", str(fact))
    kubectl = tmp_path / "kubectl"
    kubectl.write_text(r"""#!/bin/bash
[[ "$*" == "exec -i deployment/client $TARGET" ]] || exit 99
cat > request
printf 'HTTP/1.1 %s Example\r\n\r\n' "$STATUS"
exit "$RC"
""")
    kubectl.chmod(0o700)
    target = "-- nc -w 3 ingress.private.svc 8000" if level == 107 else "-c worker -- nc -w 3 station.internal 8000"
    cases = [(status, 0, 8000) for status in (403, 404, 421, 200)]
    cases += [(404, 7, 8000), (404, 124, 8000)]
    if level == 107:
        cases.append((404, 0, 8080))
    request = tmp_path / "request"
    for status, rc, port in cases:
        request.unlink(missing_ok=True)
        fact.write_text(f'{{"url":"http://ingress.private.svc:{port}"}}')
        result = subprocess.run(
            ["/bin/bash", "--noprofile", "--norc", "-i"],
            input=code + '\nprintf "alive=%s\\n" "$?"\nshopt -qo pipefail && exit 99\nexit 0\n',
            cwd=tmp_path, capture_output=True, text=True, timeout=8,
            env={"HOME": str(tmp_path), "HISTFILE": "/dev/null", "PATH": f"{tmp_path}:/usr/bin:/bin",
                 "TARGET": target, "STATUS": str(status), "RC": str(rc)},
        )
        assert result.returncode == 0, result.stderr
        if port == 8000:
            assert request.read_bytes() == b"GET / HTTP/1.1\r\nHost: wrong.station.internal\r\nConnection: close\r\n\r\n"
        else:
            assert not request.exists()
        expected = "alive=1\n" if rc or port != 8000 else f"HTTP/1.1 {status} Example\nalive=0\n"
        assert result.stdout == expected, result.stderr
