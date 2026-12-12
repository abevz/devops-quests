"""Execute the shipped shell guards so an early failure cannot be masked later."""

import json
import os
import subprocess

import pytest
import yaml

from devops_quests.catalog import ROOT


@pytest.mark.parametrize("case", ["good", "unhealthy_budget", "unready_pool", "wrong_http"])
def test_each_health_failure_survives_later_success(tmp_path, case):
    kubectl = tmp_path / "kubectl"
    kubectl.write_text('''#!/usr/bin/env python3
import json,os,sys
case=os.environ['CASE'];args=sys.argv[1:]
if args[:3]==['get','pdb','relay']:
 print(json.dumps({'status':{'currentHealthy':1 if case=='unhealthy_budget' else 2}}))
elif args[:2]==['get','deployment']:
 print(json.dumps({'items':[{'metadata':{'generation':1},'spec':{'replicas':2},'status':{'readyReplicas':1 if case=='unready_pool' else 2,'observedGeneration':1}}]}))
elif args[0]=='exec':
 print('wrong' if case=='wrong_http' else args[-1].split('//')[1].split(':')[0]+'-85')
else:raise SystemExit(3)
''')
    kubectl.chmod(0o755)
    quest = yaml.safe_load((ROOT / "quests/085/quest.yaml").read_text())
    result = subprocess.run(
        ["bash", "-c", quest["stages"][0]["objectives"][1]["check"]],
        capture_output=True, text=True, timeout=10,
        env={**os.environ, "PATH": str(tmp_path) + os.pathsep + os.environ["PATH"], "CASE": case},
    )
    assert (result.returncode == 0) is (case == "good"), result.stdout + result.stderr
    if case != "good":
        assert "[DQ:maintenance_health]" in result.stdout


def test_original_blocked_allowance_has_specific_diagnostic(tmp_path):
    kubectl = tmp_path / "kubectl"
    kubectl.write_text("#!/bin/sh\nprintf '%s\\n' " + "'" + json.dumps({"status": {"disruptionsAllowed": 0}}) + "'\n")
    kubectl.chmod(0o755)
    quest = yaml.safe_load((ROOT / "quests/085/quest.yaml").read_text())
    result = subprocess.run(
        ["bash", "-c", quest["stages"][0]["objectives"][2]["check"]],
        capture_output=True, text=True, timeout=10,
        env={**os.environ, "PATH": str(tmp_path) + os.pathsep + os.environ["PATH"]},
    )
    assert result.returncode != 0
    assert "[DQ:maintenance_allowance]" in result.stdout


@pytest.mark.parametrize(
    "level,case,expected_evictions,success",
    [
        (77, "ready", 1, True),
        (77, "delayed", 1, True),
        (77, "list_error", 0, False),
        (77, "exec_error", 1, False),
        (77, "blocked", 0, False),
        (77, "still_present", 1, False),
        (77, "api_error", 1, False),
        (77, "not_recovered", 1, False),
        (85, "ready", 2, True),
        (85, "wrong_revision", 0, False),
        (85, "missing_budget", 0, False),
        (85, "wrong_budget", 0, False),
        (85, "stale_generation", 0, False),
        (85, "not_recovered", 2, False),
    ],
)
def test_maintenance_solution_waits(tmp_path, level, case, expected_evictions, success):
    """Run the actual solution with fake Git, Kubernetes and clock, using real jq."""
    workspace = tmp_path / "quest"
    policies = workspace / "repository/policies"
    policies.mkdir(parents=True)
    (policies / "budget.yaml").write_text("spec: {minAvailable: 2}\n")
    solution = (ROOT / f"solutions/{level:03}/0.sh").read_text()
    # Confine the workstation's absolute scratch paths to this test.
    solution = solution.replace("/tmp/", "$HOME/")
    stub = r"""
git() { if [[ $3 == rev-parse ]]; then echo current; fi; }
sleep() { :; }
kubectl() {
 case "$1 $2" in
  "get application")
    rev=current
    if [[ $CASE == wrong_revision ]]; then rev=old; fi
    echo '{"status":{"sync":{"status":"Synced","revision":"'"$rev"'"}}}' ;;
  "get pdb")
    allowed=1
    if [[ $CASE == blocked || ( $CASE == not_recovered && -f calls ) ]]; then allowed=0; fi
    if [[ $CASE == delayed && ! -f observed ]]; then touch observed; allowed=0; fi
    generation=2
    if [[ $CASE == stale_generation ]]; then generation=1; fi
    status='"status":{"currentHealthy":2,"disruptionsAllowed":'"$allowed"',"observedGeneration":'"$generation"'}'
    if [[ $3 == board-budget ]]; then
      echo '{"metadata":{"generation":2},'"$status"'}'
    elif [[ $CASE == missing_budget ]]; then
      echo '{"items":[]}'
    else
      peer=companion
      if [[ $CASE == wrong_budget ]]; then peer=unrelated; fi
      echo '{"items":[{"metadata":{"name":"relay","generation":2},'"$status"'},{"metadata":{"name":"'"$peer"'","generation":2},'"$status"'}]}'
    fi ;;
  "get pods")
    echo "${4#app=}-1"
    if [[ $CASE == list_error && $6 == 'jsonpath={.items[*].metadata.name}' ]]; then return 7; fi ;;
  "get pod")
    if [[ $* != *--ignore-not-found* || $CASE == still_present ]]; then echo "uid-$3"
    elif [[ $CASE == api_error ]]; then return 7
    fi ;;
  "exec deployment/client")
    echo north-77
    if [[ $CASE == exec_error ]]; then return 7; fi ;;
  "exec board-1") touch marked_ready ;;
  "create --raw") echo evict >> calls ;;
  "rollout status") echo rollout >> calls ;;
  "patch pdb"|"annotate application"|"wait --for="*) : ;;
  *) echo "Unexpected command: $*" >&2; exit 99 ;;
 esac
}
"""
    result = subprocess.run(
        ["bash", "-c", stub + solution],
        env={
            "PATH": os.environ["PATH"],
            "HOME": str(tmp_path),
            "DQ_NAMESPACE": "demo",
            "CASE": case,
        },
        cwd=tmp_path,
        text=True,
        capture_output=True,
        timeout=15,
    )
    calls = workspace / "calls"
    events = calls.read_text().splitlines() if calls.exists() else []
    assert events.count("evict") == expected_evictions, result.stderr
    assert (result.returncode == 0) == success, result.stdout + result.stderr
    if case in {"api_error", "list_error", "exec_error"}:
        assert result.returncode == 7
    elif not success:
        assert "Timed out" in result.stderr
    if level == 77:
        assert (workspace / "marked_ready").exists() == (case != "list_error")
        assert ("rollout" in events) == success
