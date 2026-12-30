"""Public incidents use the same immutable probes in the bay and in automated checks."""
import os
import secrets
import shlex
import subprocess
from contextlib import contextmanager

import pytest

from devops_quests.catalog import ROOT, Catalog
from devops_quests.runtime import Runtime

sandbox = pytest.mark.skipif(os.getenv("DQ_INTEGRATION") != "1", reason="Explicit sandbox opt-in")


@pytest.fixture(scope="module")
def catalog():
    return Catalog()


def local_run(folder, number, command):
    # Exercise the shipped, bounded local model without a container in ordinary CI.
    path = ROOT / f"quests/{number}/setup-0.sh"
    setup = path.read_text().replace("cd ~/quest", 'cd "$PWD"', 1)
    return subprocess.run(
        ["bash", "-c", setup + "\n" + command], cwd=folder, text=True, capture_output=True,
        check=True, timeout=10,
    ).stdout.splitlines()


@contextmanager
def bay(catalog, number):
    runtime = Runtime(ROOT / ".state/runtime")
    run = {"id": secrets.token_hex(12), "level": number}

    def execute(script, success=True):
        result = runtime.exec(run, "set -euo pipefail\ncd ~/quest\n" + script, check=False, timeout=30)
        assert (result.returncode == 0) == success, (result.stdout, result.stderr)
        return result.stdout

    try:
        runtime.create(run)
        execute(catalog.script(number, 0, "setup"))
        runtime.capture_facts(dict(run, stage=0), catalog.quests[number]["immutable"][0])
        yield execute, catalog.script(number, 0, "check"), (ROOT / f"solutions/{number}/0.sh").read_text()
    finally:
        runtime.teardown(run)


def test_zalando_dns_waves(tmp_path, catalog):
    assert catalog.quests[131]["incident"]["company"] == "Zalando"
    assert local_run(tmp_path, 131, "python3 -I burst.py") == [
        "app=4/8 fresh=4 http404=8 retries=16 dns=24 servfail=12"
    ] * 3


@sandbox
def test_zalando_dns_recovery(catalog):
    for _ in range(2):
        with bay(catalog, 131) as (execute, check, solve):
            assert "app=4/8" in execute(check, False)
            execute("""echo '{"attempts":3, "reuse":1, "capacity":24}' > policy.json""")
            temporary = execute(check, False)
            assert "app=8/8" in temporary and "retries=12" in temporary
            assert "[DQ:probe_0_0]" not in temporary
            assert "[DQ:probe_0_1]" in temporary and "[DQ:probe_0_2]" in temporary
            execute(solve)
            assert "retries=0 dns=2 servfail=0" in execute(check)
            for name, substitute in [
                ("clients.txt", "desk-1"), ("load.json", '{"waves":0}'),
                ("load.json", '{"waves":1}'), ("burst.py", "print('app=8/8')"),
                ("policy.json", '{"attempts":0,"reuse":1,"capacity":24}'),
            ]:
                execute(f"mv {name} saved && echo {shlex.quote(substitute)} > {name}")
                assert "[DQ:probe_0_0]" in execute(check, False)
                execute(f"mv saved {name}")
            execute(check)
