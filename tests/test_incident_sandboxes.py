"""Public incidents use the same immutable probes in the bay and in automated checks."""
import hashlib
import json
import os
import secrets
import shlex
import subprocess
import time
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


def test_openai_api_cache_and_cost(tmp_path, catalog):
    assert catalog.quests[132]["incident"]["company"] == "OpenAI"
    rows = local_run(tmp_path, 132, "python3 -I fleet.py")
    assert len(rows) == 8 and rows[-1] == "stopped: discovery failed"
    assert all("cost=4/16 rejected=0 samples=2/2" in line for line in rows[:4])
    assert all("planned=64 telemetry.LIST=3 cost=24/16" in line for line in rows[4:7])
    assert all("service=1 rollback=0" in line for line in rows[4:6])
    assert "service=0 rollback=0" in rows[6]


@sandbox
def test_openai_api_recovery(catalog):
    for _ in range(2):
        with bay(catalog, 132) as (execute, check, solve):
            assert "service=0 rollback=0" in execute(check, False)
            execute("touch pause")
            paused = execute(check, False)
            assert "samples=0/8" in paused and "service=1 rollback=1" in paused
            assert "[DQ:probe_0_1]" in paused
            assert "[DQ:probe_0_0]" not in paused and "[DQ:probe_0_2]" not in paused
            execute(solve)
            assert "samples=8/8 address=green service=1 rollback=1" in execute(check)
            execute("""echo '{"scope":"assigned","shards":4,"period":2}' > collector.json""")
            assert "[DQ:probe_0_1]" in execute(check, False)
            execute("""echo '{"scope":"full","shards":2,"period":1}' > collector.json""")
            assert "[DQ:probe_0_2]" in execute(check, False)
            execute("""echo '{"scope":"full","shards":1,"period":1}' > collector.json""")
            execute(check)
            execute("""echo '{"scope":"full","shards":999,"period":1}' > collector.json""")
            execute(check, False)


def test_datadog_boot_vs_restart(tmp_path, catalog):
    assert catalog.quests[133]["incident"]["company"] == "Datadog"
    rows = local_run(tmp_path, 133, "python3 -I paths.py")
    assert rows[0].startswith("boot:networkd->cni peers=2/2")
    assert rows[1].startswith("restart:networkd peers=0/2")
    assert rows[1].split("routes=")[1] == rows[2].split("routes=")[1]
    assert all("peers=0/2" in line for line in rows[2:])


def host_routes(*, exclude_bridge=None):
    # Keep host addresses out of assertion output. Exclude expiring timers.
    records = []
    for family in ("-4", "-6"):
        routes = subprocess.check_output(
            ["ip", "-j", family, "route", "show", "table", "all"], timeout=5
        )
        for route in json.loads(routes):
            if exclude_bridge and route.get("dev") == exclude_bridge:
                continue
            route.pop("expires", None)
            records.append(family + json.dumps(route, sort_keys=True))
    assert records
    return hashlib.sha256("\n".join(sorted(records)).encode()).hexdigest()


def stable_bay_routes():
    # IPv6 address detection can add local veth routes after Docker reports ready.
    # Require a quiet baseline before probing, never retry a mismatch after a probe.
    start = quiet_since = time.monotonic()
    previous = host_routes()
    while time.monotonic() - start < 15:
        time.sleep(0.25)
        current = host_routes()
        if current != previous:
            previous = current
            quiet_since = time.monotonic()
        elif time.monotonic() - quiet_since >= 3:
            return current
    pytest.fail("Host routing did not stabilize before the exercise")


@sandbox
def test_datadog_network_isolation(catalog):
    # The disposable bridge can be created on first use and outlive both containers.
    bridge = Runtime(ROOT / ".state/runtime").bridge
    baseline = host_routes(exclude_bridge=bridge)
    host_ns = os.stat("/proc/self/ns/net").st_ino
    for _ in range(2):
        with bay(catalog, 133) as (execute, check, solve):
            # Docker brings up the bridge and adds a veth for the lifetime of the bay.
            # Compare complete tables at equivalent points, without ignoring interfaces.
            active = stable_bay_routes()
            assert int(execute("stat -Lc %i /proc/self/ns/net")) != host_ns
            assert int(execute("id -u")) != 0
            assert not int(execute("awk '/^CapEff:/{print $2}' /proc/self/status"), 16) & (1 << 12)
            initial = execute(check, False)
            assert "current peers=0/2" in initial and "event=2 peers=0/2" in initial
            execute("python3 -I paths.py reconcile")
            temporary = execute(check, False)
            assert "current peers=2/2" in temporary and "event=1 peers=0/2" in temporary
            assert "[DQ:probe_0_0]" not in temporary and "[DQ:probe_0_1]" in temporary
            assert "[DQ:probe_0_2]" in temporary
            assert host_routes() == active
            execute("echo '{}' > routes.json")
            execute("""echo '{"links":["uplink"],"foreign":"prune"}' > networkd.json""")
            assert "current peers=0/2" in execute(check, False)
            execute("""echo '{"192.0.2.0/24":["uplink","networkd"]}' > routes.json""")
            execute("python3 -I paths.py reconcile")
            execute(check)
            execute(solve)
            success = execute(check)
            assert all(f"{phase} peers=2/2" in success for phase in ("current", "event=1", "event=2"))
            execute("""echo 'print("peers=2/2")' > paths.py""")
            execute(check, False)
            assert host_routes() == active
        assert host_routes(exclude_bridge=bridge) == baseline
