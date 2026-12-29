"""Run shipped objectives with synthetic kubectl observations, including late failures."""

import json
import os
from pathlib import Path
import subprocess

import pytest
import yaml

from devops_quests.engine import Engine

ROOT = Path(__file__).resolve().parents[1]
# Level, stage, objective, distinguishing argument, expected body, diagnostic.
CASES = [
    (7, 0, 2, "printenv ROUTE", "north", "condition_2"),
    (14, 0, 2, "printenv ROUTE", "north", "condition_2"),
    (17, 0, 3, "printenv ROUTE", "retired", "condition_3"),
    (30, 1, 0, "printenv RELEASE", "release-30", "consumer_release"),
    (30, 1, 0, "http://relay:8080/", "signalrail", "service_http"),
    (45, 0, 3, "cat /data/route.txt", "north-45", "reader_content"),
    (50, 1, 3, "http://127.0.0.1:8080", "north-50", "delivery_http"),
    (54, 0, 1, "printenv ROUTE", "north", "handover_route"),
    (77, 0, 3, "http://board:8080", "north-77", "pdb_http"),
    (85, 0, 1, "http://relay:8080", "relay-85", "maintenance_health"),
    (85, 0, 1, "http://companion:8080", "companion-85", "maintenance_health"),
    (94, 0, 3, "wget", "north-94", "performance_sample"),
    (94, 0, 6, "wget", "north-94", "performance_http"),
    (107, 0, 1, "Host: station.internal", "north-107", "http"),
    (110, 1, 3, "Host: station.internal", "north-110", "http"),
    (111, 0, 3, "http://shelf-0.shelf:8080", "ledger-111", "http"),
    (118, 0, 2, "http://10.0.0.1:8080", "north-118", "pod"),
    (118, 0, 2, "http://10.0.0.2:8080", "north-118", "vip"),
    (120, 0, 4, "http://shelf-0.shelf:8080", "ledger-120", "http"),
]

KUBECTL = r"""#!/bin/bash
set -eu
case "$*" in
  *" -- nc "*)
    [[ "$*" == *" -i "* && "$*" == *"deployment/client"* ]] || exit 96
    if [[ $LEVEL == 110 ]]; then
      [[ "$*" == *" -c worker -- "* && "$*" == *" station.internal 8000" ]] || exit 96
    else
      [[ "$*" == *" ingress.private.svc 8000" ]] || exit 96
    fi
    request=$(cat)
    [[ $request == $'GET / HTTP/1.1\r\nHost: wrong.station.internal\r\nConnection: close\r\n\r' ]] || exit 96
    printf '%s' "$RESPONSE"; exit "$HOST_STATUS" ;;
  "exec "*" -- sh -c "*) echo 0 ;;
  "exec "*"$TARGET"*) echo "$BODY"; exit "$STATUS" ;;
  "exec "*"printenv RELEASE") echo release-30 ;;
  "exec "*"http://relay:8080/") echo signalrail ;;
  "exec "*"http://relay:8080") echo relay-85 ;;
  "exec "*"http://companion:8080") echo companion-85 ;;
  "exec "*"Host: station.internal"*) echo "north-$LEVEL" ;;
  "exec "*"http://10.0.0."*) echo north-118 ;;
  "exec "*"nslookup "*) exit 0 ;;
  "exec "*"client-pod "*"wget "*) echo ledger-111 ;;
  "rollout status "*) exit 0 ;;
  "get deployment relay -o json") echo "$RELAY"; exit "$STATUS" ;;
  "get deploy/route-worker "*) echo '{"spec":{"replicas":1},"status":{"readyReplicas":1}}' ;;
  "get pods -l app=quarantine "*) echo '{"items":[{"metadata":{"name":"bad"},"status":{"phase":"Running"}}]}' ;;
  "get pdb relay "*) echo '{"status":{"currentHealthy":2}}' ;;
  "get deployment relay companion "*) echo '{"items":[{"spec":{"replicas":2},"metadata":{"generation":1},"status":{"readyReplicas":2,"observedGeneration":1}}]}' ;;
  "get service board "*) echo '{"spec":{"clusterIP":"10.0.0.2"}}'; exit "$SERVICE_STATUS" ;;
  "get pod -l app=board "*) echo 10.0.0.1; exit "$IP_STATUS" ;;
  "get ingress board "*) cat ingress.json ;;
  "get configmap policy "*) echo '{"data":{"delay":"1"}}' ;;
  "get deployment client "*) echo '{"metadata":{"uid":"d"},"spec":{"replicas":1},"status":{"readyReplicas":1}}' ;;
  "get replicasets "*) echo '{"items":[{"metadata":{"uid":"r","ownerReferences":[{"kind":"Deployment","uid":"d","controller":true}]}}]}' ;;
  "get pods "*) cat pods.json ;;
  "get "*) echo '{}' ;;
  *) exit 97 ;;
esac
"""


def probe(tmp_path, level, stage, index, **env):
    workspace = tmp_path / "quest"
    workspace.mkdir(exist_ok=True)
    kubectl = tmp_path / "kubectl"
    kubectl.write_text(KUBECTL)
    kubectl.chmod(0o700)

    def write(name, value):
        (workspace / name).write_text(json.dumps(value))

    write("ingress-target.json", {"class": "private", "url": env.pop("URL", "http://ingress.private.svc:8000")})
    path = {"path": "/", "pathType": "Prefix", "backend": {"service": {"name": "board", "port": {"number": 8080}}}}
    write("ingress.json", {"spec": {"ingressClassName": "private", "rules": [
        {"host": "station.internal", "http": {"paths": [path]}},
    ]}})
    write("performance-identities.json", {
        "contract": {"policyConfigMap": "policy"}, "policy": {"delay": "1"}, "identities": {},
    })
    write("discovery-identities.json", {
        "contract": {"consumer": "client", "container": "worker", "port": 8080, "response": "ledger-111"},
        "source": {"claim": "ledger", "pod": "shelf-0", "service": "shelf"}, "image": "worker",
    })
    write("pods.json", {"items": [{
        "metadata": {"name": "client-pod", "ownerReferences": [{"kind": "ReplicaSet", "uid": "r", "controller": True}]},
        "spec": {"containers": [{"name": "worker", "image": "worker"}]},
        "status": {"phase": "Running", "containerStatuses": [{"name": "worker", "ready": True, "state": {"running": {}}}]},
    }]})
    directory = ROOT / f"quests/{level:03}"
    if index is None:
        source = (directory / f"check-{stage}.sh").read_text()
    else:
        goal = yaml.safe_load((directory / "quest.yaml").read_text())["stages"][stage]["objectives"][index]
        source = "set -euo pipefail\ncd ~/quest\n" + goal["check"]
    return subprocess.run(
        ["bash", "--noprofile", "--norc", "-s"],
        input=source.replace("/run/dq/facts/0/", str(workspace) + "/"),
        env={"HOME": str(tmp_path), "TMPDIR": str(tmp_path), "PATH": f"{tmp_path}:{os.environ['PATH']}",
             "DQ_NAMESPACE": "demo", "LEVEL": str(level), "TARGET": "unused", "IP_STATUS": "0",
             "SERVICE_STATUS": "0", "HOST_STATUS": "0", "RESPONSE": "HTTP/1.1 404 Not Found\r\n\r\n", **env},
        capture_output=True, text=True, timeout=10,
    )


@pytest.mark.parametrize("case", ["ready", "named-port", "zero", "missing-probe", "unavailable", "failed-get"])
def test_021_rollout_requires_available_http_probed_replicas(tmp_path, case):
    worker = {"name": "worker", "readinessProbe": {"httpGet": {"path": "/", "port": 8080}}}
    if case == "missing-probe":
        del worker["readinessProbe"]
    if case == "named-port":
        worker["ports"] = [{"name": "http", "containerPort": 8080}]
        worker["readinessProbe"]["httpGet"]["port"] = "http"
    replicas = 0 if case == "zero" else 1
    relay = {
        "spec": {"replicas": replicas, "template": {"spec": {"containers": [worker]}}},
        "status": {"updatedReplicas": replicas, "availableReplicas": 0 if case == "unavailable" else replicas},
    }
    result = probe(tmp_path, 21, 0, 0, RELAY=json.dumps(relay), STATUS="7" if case == "failed-get" else "0")
    success = case in {"ready", "named-port"}
    assert (result.returncode == 0) == success
    assert ("[DQ:condition_0]" in result.stdout + result.stderr) != success


@pytest.mark.parametrize("level,stage,index,target,expected,marker", CASES)
def test_exec_requires_success_and_expected_value(tmp_path, level, stage, index, target, expected, marker):
    for status, body in [(0, expected), (7, expected), (124, expected), (0, "wrong"), (0, expected)]:
        result = probe(tmp_path, level, stage, index, TARGET=target, STATUS=str(status), BODY=body)
        success = status == 0 and body == expected
        output = result.stdout + result.stderr
        assert (result.returncode == 0) == success, (status, body, output)
        key = "host_probe" if level in (107, 110) and status else marker
        assert (f"[DQ:{key}]" in output) == (not success), output
        if not success:
            reason = "not_ready" if status else "unsatisfied"
            assert Engine.probe_reason(output) == f"checks.cause.{reason}"


@pytest.mark.parametrize("level,stage,index", [(107, 0, 2), (107, 0, None), (110, 1, 3)])
def test_wrong_host_needs_observed_http_rejection(tmp_path, level, stage, index):
    for code in (404, 403, 421, 200, 302, 400, 503, 404):
        response = f"HTTP/1.1 {code} Status\r\nConnection: close\r\n\r\nbody"
        result = probe(tmp_path, level, stage, index, RESPONSE=response)
        assert (result.returncode == 0) == (code in (403, 404, 421)), (code, result.stdout)
        if result.returncode:
            assert "[DQ:wrong]" in result.stdout
    for status in ("1", "7", "124", "127"):
        result = probe(tmp_path, level, stage, index, HOST_STATUS=status)
        assert result.returncode and "[DQ:host_probe]" in result.stdout
    for value in ("", "DNS error", "HTTP/1.1 404 Not Found", "HTTP/1.1 404 Bad\r\n\r", "bad\r\nHTTP/1.1 404 Not Found\r\n\r\n"):
        result = probe(tmp_path, level, stage, index, RESPONSE=value)
        assert result.returncode and "[DQ:host_probe]" in result.stdout


@pytest.mark.parametrize("index", [1, 2])
def test_ingress_needs_supplied_url(tmp_path, index):
    assert probe(tmp_path, 107, 0, index, URL="").returncode


@pytest.mark.parametrize("variable", ["IP_STATUS", "SERVICE_STATUS"])
def test_failed_address_lookup_cannot_supply_a_partial_value(tmp_path, variable):
    assert probe(tmp_path, 118, 0, 2, TARGET="wget", BODY="north-118", STATUS="0", **{variable: "7"}).returncode
