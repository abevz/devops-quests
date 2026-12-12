"""Entry guard and lifecycle for the eight short examples, installed together by LabRuntime."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

import yaml


OWNER = "devops-quests.example/owner"
TARGETS = {
    "probes": ["Pod/probe"],
    "placement": ["Pod/placed"],
    "resources": ["Pod/oversized", "Pod/bounded"],
    "networking": ["Pod/web", "Service/web"],
    "storage": ["PersistentVolumeClaim/data", "Pod/writer"],
    "configuration": ["ConfigMap/settings", "Pod/reader"],
    "disruption": ["Deployment/web", "PodDisruptionBudget/web"],
    "troubleshooting": ["Pod/crash", "Pod/missing"],
}


def require(ok, message):
    if not ok:
        raise SystemExit(message)


def kube(*args, body=None):
    return subprocess.run(
        ["kubectl", *args],
        check=True,
        text=True,
        stdout=subprocess.PIPE,
        input=json.dumps(body) if body is not None else None,
    ).stdout.strip()


def get(*args):
    raw = kube("get", *args, "--ignore-not-found", "-o", "json")
    return json.loads(raw) if raw else None


def lab_owner():
    # The installation ID and the Lab ID are independent. The admin context
    # keeps kubeadm's cluster/user names, and does not set a default namespace.
    node = os.environ.get("DQ_NODE_NAME", "")
    bay = os.environ.get("DQ_NAMESPACE", "")
    require(
        os.environ.get("KUBECONFIG") == "/run/dq/kubeconfig"
        and re.fullmatch("dq-lab-[0-9a-f]{10}-control-plane", node)
        and re.fullmatch("dq-[0-9a-f]{24}", bay)
        and (Path.home() / "lab/images.env").is_file()
        and kube("config", "current-context")
        == "kind-" + node.removesuffix("-control-plane"),
        "Use the Kubernetes Lab workstation and its original context.",
    )
    anchor = get("namespace", bay)
    require(
        anchor
        and anchor["metadata"]["name"] == bay
        and not anchor["metadata"].get("deletionTimestamp"),
        "Missing Lab namespace.",
    )
    control = get("node", node)
    require(control and control["metadata"]["name"] == node, "Wrong Lab control plane.")
    return bay + ":" + anchor["metadata"]["uid"]


def owned(obj, owner):
    meta = obj["metadata"]
    require(
        meta.get("annotations", {}).get(OWNER) == owner
        and not meta.get("deletionTimestamp"),
        "Refusing foreign or terminating resource: " + meta["name"],
    )


def delete_owned(ns, key, obj):
    # The Lab client takes DeleteOptions via --raw. Never retry by name.
    kind, name = key.lower().split("/")
    group = {"deployment": "apis/apps/v1", "poddisruptionbudget": "apis/policy/v1"}.get(
        kind, "api/v1"
    )
    path = f"/{group}/namespaces/{ns}/{kind}s/{name}"
    uid = obj["metadata"]["uid"]
    require(uid, "Missing UID for " + key)
    body = {"apiVersion": "v1", "kind": "DeleteOptions", "preconditions": {"uid": uid}}
    kube("delete", "--raw=" + path, "-f", "-", body=body)
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        current = get(key.lower(), "-n", ns)
        if current is None:
            return
        require(
            current["metadata"]["uid"] == uid,
            "Resource replaced during deletion: " + key,
        )
        time.sleep(1)
    raise SystemExit("Deletion timed out: " + key)


def main(action):
    example = Path.cwd().name
    targets = TARGETS[example]
    ns = "lab-" + example
    owner = lab_owner() + ":" + example
    namespace = get("namespace", ns)
    if namespace is None:
        if action == "cleanup":
            return
        require(action == "run", "Run this example first.")
        namespace = json.loads(
            kube(
                "create",
                "-f",
                "-",
                "-o",
                "json",
                body={
                    "apiVersion": "v1",
                    "kind": "Namespace",
                    "metadata": {"name": ns, "annotations": {OWNER: owner}},
                },
            )
        )
    owned(namespace, owner)
    owner += ":" + namespace["metadata"]["uid"]
    live = {key: get(key.lower(), "-n", ns) for key in targets}
    for obj in live.values():
        if obj:
            owned(obj, owner)

    if action == "cleanup":
        # A namespace can also contain the learner's own objects. Never delete it.
        for key in reversed(targets):
            if live[key]:
                delete_owned(ns, key, live[key])
        return
    if action in {"check", "remove-writer"}:
        require(
            all(live.values()),
            "Missing example resources. Run cleanup.sh, then run.sh.",
        )
        if action == "remove-writer":
            require(example == "storage", "Unexpected example.")
            delete_owned(ns, "Pod/writer", live["Pod/writer"])
        return

    if action == "writer":
        require(
            example == "storage"
            and live["PersistentVolumeClaim/data"]
            and not live["Pod/writer"],
            "Expected the original claim and no writer.",
        )
    else:
        require(
            action == "run" and not any(live.values()),
            "Run cleanup.sh before repeating this example.",
        )
    source = (
        Path("objects.yaml.in")
        .read_text()
        .replace("$DQ_APP_IMAGE", os.environ["DQ_APP_IMAGE"])
    )
    objects = list(yaml.safe_load_all(source))
    require(
        [o["kind"] + "/" + o["metadata"]["name"] for o in objects] == targets,
        "Unexpected resources in the example.",
    )
    if example == "disruption":
        # A learner's unrelated app=web Pod must not be adopted or counted.
        selector = {
            "app": "web",
            "devops-quests.example/lab": os.environ["DQ_NAMESPACE"],
        }
        for obj in objects:
            obj["spec"]["selector"]["matchLabels"] = selector
        objects[0]["spec"]["template"]["metadata"]["labels"] = selector
    for key, obj in zip(targets, objects):
        if live[key]:
            continue
        meta = obj["metadata"]
        require(meta.get("namespace", ns) == ns, "Wrong namespace.")
        meta.setdefault("annotations", {})[OWNER] = owner
        kube("-n", ns, "create", "-f", "-", body=obj)


if __name__ == "__main__":
    main(sys.argv[1])
