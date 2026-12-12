"""Lifecycle for the short GitOps examples. Both share the Lab's station repository."""

import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time

import yaml


OWNER = "devops-quests.example/owner"
example = Path.cwd().name
app = "lab-" + example
settings = app + "-settings"
web = app + "-web"
job = app + "-preflight"
targets = [
    f"application/{app}",
    f"job/{job}",
    f"service/{web}",
    f"deployment/{web}",
    f"configmap/{settings}",
]


def require(ok, message):
    if not ok:
        raise SystemExit(message)


def output(*args, body=None):
    return subprocess.run(
        args,
        text=True,
        check=True,
        stdout=subprocess.PIPE,
        input=json.dumps(body) if body is not None else None,
    ).stdout.strip()


def get(resource):
    scope = [] if resource.startswith(("namespace/", "node/")) else ["-n", namespace]
    raw = output("kubectl", *scope, "get", resource, "--ignore-not-found", "-o", "json")
    return json.loads(raw) if raw else None


def lab_owner():
    # Use the issued workstation identity. Do not execute arbitrary platform.env content.
    node = os.environ.get("DQ_NODE_NAME", "")
    require(
        example in {"sync", "drift"}
        and os.environ.get("KUBECONFIG") == "/run/dq/kubeconfig"
        and re.fullmatch("dq-lab-[0-9a-f]{10}-control-plane", node)
        and re.fullmatch("dq-[0-9a-f]{24}", namespace)
        and output("kubectl", "config", "current-context")
        == "kind-" + node.removesuffix("-control-plane"),
        "Use the GitOps Lab workstation and its original context.",
    )
    platform = (Path.home() / "lab/platform.env").read_text()
    argo = "dq-platform-" + namespace[3:]
    for key, expected in (
        ("LAB_NAMESPACE", namespace),
        ("GIT_URL", url),
        ("ARGO_NAMESPACE", argo),
    ):
        values = [
            shlex.split(line)
            for line in platform.splitlines()
            if line.startswith(f"export {key}=")
        ]
        require(
            values and all(v == ["export", f"{key}={expected}"] for v in values),
            "Wrong GitOps Lab configuration.",
        )
    control = get("node/" + node)
    require(control and control["metadata"]["name"] == node, "Wrong control plane.")
    # Platform.argocd labels the controller namespace, not the Lab workspace.
    controller = get("namespace/" + argo)
    require(controller, "Missing Lab controller namespace.")
    meta = controller["metadata"]
    labels = meta.get("labels", {})
    require(
        meta["name"] == argo
        and not meta.get("deletionTimestamp")
        and labels.get("devops-quests") == "true"
        and labels.get("devops-quests.installation")
        == node.removeprefix("dq-lab-").removesuffix("-control-plane"),
        "This Argo CD namespace belongs to a different installation.",
    )
    anchor = get("namespace/" + namespace)
    require(anchor, "Missing Lab namespace.")
    anchor = anchor["metadata"]
    require(
        anchor["name"] == namespace and not anchor.get("deletionTimestamp"),
        "Wrong namespace.",
    )
    return app + ":" + anchor["uid"]


def manifests(owner):
    directory = Path(__file__).with_name("short-manifests")
    allowed = {
        "settings.yaml": ("v1", "ConfigMap", settings),
        "web.yaml": ("apps/v1", "Deployment", web),
        "service.yaml": ("v1", "Service", web),
        "preflight.yaml": ("batch/v1", "Job", job),
    }
    require(
        not directory.is_symlink()
        and {p.name for p in directory.iterdir()} == set(allowed),
        "Unexpected or missing manifest. Preserve other files outside short-manifests.",
    )
    files = {}
    for filename, expected in allowed.items():
        path = directory / filename
        require(path.is_file() and not path.is_symlink(), "Unexpected manifest entry.")
        text = (
            path.read_text()
            .replace("LAB_PREFIX", app)
            .replace("LAB_IMAGE", os.environ["DQ_APP_IMAGE"])
        )
        obj = yaml.safe_load(text)
        meta = obj["metadata"]
        require(
            (obj["apiVersion"], obj["kind"], meta.get("name")) == expected
            and "generateName" not in meta
            and "namespace" not in meta
            and OWNER not in meta.get("annotations", {}),
            "Unexpected manifest identity: " + filename,
        )
        meta.setdefault("annotations", {})[OWNER] = owner
        files[path.name] = yaml.safe_dump(obj)
    return files


def git(*args):
    return output("git", "-C", "repo", *args)


def checkout(owner, *, initial=False):
    # Only fast-forward a clean checkout belonging to this Lab. Never stage
    # a learner's local changes or overwrite a different manifest tree.
    desired = manifests(owner)
    repo = Path("repo")
    if not repo.exists() and initial:
        output("git", "init", "-b", "main", "repo")
        git("remote", "add", "origin", url)
    require(
        not repo.is_symlink()
        and (repo / ".git").is_dir()
        and git("remote", "get-url", "origin") == url
        and git("remote", "get-url", "--push", "--all", "origin") == url
        and git("branch", "--show-current") == "main"
        and not git("status", "--porcelain", "--untracked-files=all"),
        "Expected a clean Lab checkout of main. Preserve your changes before continuing.",
    )
    if git("ls-remote", "--heads", "origin", "refs/heads/main"):
        git("fetch", "origin", "main")
        git("merge", "--ff-only", "FETCH_HEAD")
        require(
            git("rev-parse", "HEAD") == git("rev-parse", "FETCH_HEAD"),
            "Local commits on main.",
        )
    else:
        require(not git("branch", "--list"), "Remote main is missing.")
    path = repo / app
    if path.exists():
        require(path.is_dir() and not path.is_symlink(), "Unexpected manifest path.")
        existing = {}
        for file in path.iterdir():
            require(
                file.is_file() and not file.is_symlink(), "Unexpected manifest entry."
            )
            existing[file.name] = file.read_text()
        pruned = {k: v for k, v in desired.items() if k != "settings.yaml"}
        require(
            existing == desired
            or (example == "drift" and initial and existing == pruned),
            "Refusing to overwrite edited or foreign manifests.",
        )
    else:
        require(
            initial and not path.is_symlink(), "Missing or unexpected manifest path."
        )
        path.mkdir()
    return path, desired


def publish(owner, remove=False):
    path, desired = checkout(owner, initial=not remove)
    if remove:
        paths = [f"{app}/settings.yaml"]
        git("rm", "--", *paths)
    else:
        for name, text in desired.items():
            dest = path / name
            if not dest.exists():
                with dest.open("x") as new:
                    new.write(text)
        paths = [f"{app}/{name}" for name in desired]
        git("add", "--", *paths)
    if git("diff", "--cached", "--name-only", "--", *paths):
        git("commit", "-m", "Update " + app, "--", *paths)
        git("push", "origin", "HEAD:main")
    return git("rev-parse", "HEAD")


def delete_owned(ns, key, obj):
    # The Lab client takes DeleteOptions via --raw. Never retry by name.
    kind, name = key.lower().split("/")
    group = {
        "application": "apis/argoproj.io/v1alpha1",
        "job": "apis/batch/v1",
        "deployment": "apis/apps/v1",
    }.get(kind, "api/v1")
    path = f"/{group}/namespaces/{ns}/{kind}s/{name}"
    uid = obj["metadata"]["uid"]
    require(uid, "Missing UID for " + key)
    body = {"apiVersion": "v1", "kind": "DeleteOptions", "preconditions": {"uid": uid}}
    output("kubectl", "delete", "--raw=" + path, "-f", "-", body=body)
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        current = get(key)
        if current is None:
            return
        require(
            current["metadata"]["uid"] == uid,
            "Resource replaced during deletion: " + key,
        )
        time.sleep(1)
    raise SystemExit("Deletion timed out: " + key)


def main(action):
    owner = lab_owner()
    source = {"repoURL": url, "targetRevision": "main", "path": app}
    destination = {"server": "https://kubernetes.default.svc", "namespace": namespace}
    live = {key: get(key) for key in targets}
    for key, obj in live.items():
        if obj:
            meta = obj["metadata"]
            require(
                meta.get("annotations", {}).get(OWNER) == owner
                and not meta.get("deletionTimestamp"),
                "Refusing foreign or terminating resource: " + key,
            )
    application = live[targets[0]]
    if application:
        spec = application["spec"]
        require(
            spec["source"] == source
            and spec["destination"] == destination
            and spec["project"] == "station"
            and not spec.get("sources")
            and not application["metadata"].get("finalizers"),
            "Unexpected Application ownership.",
        )
    if action == "cleanup":
        for key in targets:
            if live[key]:
                delete_owned(namespace, key, live[key])
        return
    if action == "run":
        require(
            not any(live.values()),
            "First run cleanup.sh in this example. Creation times must be fresh.",
        )
        revision = publish(owner)
        output(
            "kubectl",
            "-n",
            namespace,
            "create",
            "-f",
            "-",
            body={
                "apiVersion": "argoproj.io/v1alpha1",
                "kind": "Application",
                "metadata": {"name": app, "annotations": {OWNER: owner}},
                "spec": {
                    "project": "station",
                    "source": source,
                    "destination": destination,
                    "syncPolicy": {"retry": {"limit": 0}},
                },
                "operation": {"sync": {"revision": revision, "prune": False}},
            },
        )
        return
    require(all(live.values()), "Incomplete example. Run cleanup.sh, then run.sh.")
    for item in application.get("status", {}).get("resources", []):
        key = item["kind"].lower() + "/" + item["name"]
        require(
            key in targets[1:] and item.get("namespace") == namespace,
            "Unexpected resource tracked by this Application.",
        )
    if action == "prune" and example == "drift":
        print(publish(owner, remove=True))
    else:
        require(
            action == "check"
            and application["spec"].get("syncPolicy", {}).get("automated") is None,
            "Expected manual sync at the start of the experiment.",
        )
        if example == "drift":
            checkout(owner)


if __name__ == "__main__":
    namespace = os.environ.get("DQ_NAMESPACE", "")
    url = f"http://gitea-{namespace[3:]}:3000/rail/station.git"
    main(sys.argv[1])
