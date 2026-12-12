"""CPU proof comes from the live serving container, never the mutable worksheet."""

import os
import subprocess

import pytest
import yaml

from devops_quests.catalog import ROOT


def check(index=3):
    current = yaml.safe_load((ROOT / "quests/094/quest.yaml").read_text())["stages"][0][
        "objectives"
    ][index]["check"]
    # These fixtures model the original sampler, not the new consumer API state.
    # Keep the frozen counter and worksheet logic. Run today's HTTP check,
    # including its exit-status guard, before the separate consumer API checks.
    original = (
        (ROOT / "tests/fixtures/deepen-performance/094-legacy-check.sh")
        .read_text()
        .split("(\nset -e\n")[index + 1]
        .split("\n)\n[ $? -eq 0 ] || failed=1\n", 1)[0]
    )
    if index == 3:
        sampler, http = original.rsplit("\n", 1)
        assert sampler + "\n)\ndq_legacy_status=$?" in current
        request = http.removeprefix('test "').removesuffix('" = north-94')
        observed = current.split("(\nset -euo pipefail\n", 1)[1].split("python3 -I - <<'DQ_PERFORMANCE'", 1)[0]
        assert f"if ! body={request}; then" in observed
        assert 'if ! test "$body" = north-94; then' in observed
        return observed
    assert (
        "set +e\n(\nset -euo pipefail\n" + original + "\n)\ndq_legacy_status=$?"
        in current
    )
    return original


@pytest.mark.parametrize(
    "sample,body,accepted",
    [
        ("0", "north-94", True),
        ("5", "north-94", True),
        ("6", "north-94", False),
        ("20", "north-94", False),
        ("0", "wrong", False),
        ("garbage", "north-94", False),
    ],
)
def test_cpu_sampling_and_http_are_both_required(tmp_path, sample, body, accepted):
    executable = tmp_path / "kubectl"
    executable.write_text("""#!/usr/bin/env python3
import os,sys
assert sys.argv[1:6]==['exec','--pod-running-timeout=2s','deployment/board','-c','worker']
if 'wget' in sys.argv:print(os.environ['DQ_TEST_HTTP'])
else:
 assert 'cpu.stat' in sys.argv[-1] and 'sleep 2' in sys.argv[-1]
 print(os.environ['DQ_TEST_SAMPLE'])
""")
    executable.chmod(0o755)
    # A forged worksheet must not replace the trusted runtime counter sample.
    (tmp_path / "measure.sh").write_text("echo 0\n")
    env = {
        **os.environ,
        "PATH": str(tmp_path) + os.pathsep + os.environ["PATH"],
        "DQ_TEST_SAMPLE": sample,
        "DQ_TEST_HTTP": body,
    }
    result = subprocess.run(
        ["bash", "-c", check()],
        cwd=tmp_path,
        env=env,
        text=True,
        capture_output=True,
        timeout=5,
    )
    assert (result.returncode == 0) is accepted


@pytest.mark.parametrize(
    "sample,accepted",
    [
        ("0", True),
        ("5", True),
        ("005", True),
        ("6", False),
        ("-1", False),
        ("garbage", False),
        ("", False),
    ],
)
def test_worksheet_output_must_be_a_valid_nonnegative_sample(
    tmp_path, sample, accepted
):
    source = check(5)
    (tmp_path / "measure.sh").write_text('printf "%s\\n" "$DQ_TEST_SAMPLE"\n')
    result = subprocess.run(
        ["bash", "-c", source],
        cwd=tmp_path,
        env={**os.environ, "DQ_TEST_SAMPLE": sample},
        text=True,
        capture_output=True,
        timeout=5,
    )
    assert (result.returncode == 0) is accepted
