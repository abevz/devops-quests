"""Install the actual Lab payload. Only synthetic CLI processes may access Lab state."""

import json
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest
import yaml

from devops_quests.catalog import ROOT, Catalog
from devops_quests.lab_runtime import LabRuntime
from devops_quests.runtime import Runtime


# Commands have a private PATH; no real kubectl, Git, Docker or credentials.
CLI = r"""
import json, os, sys
from pathlib import Path

args = sys.argv[1:]
home = Path.home()
path = home / "state.json"
state = json.loads(path.read_text())
cmd = Path(sys.argv[0]).name
with (home / "trace").open("a") as log:
    print(cmd, *args, file=log)
def save():
    path.write_text(json.dumps(state))
def emit(data):
    print(json.dumps(data))
def resource(name):
    return {"metadata":{"name":name, "uid":"uid-" + name,"resourceVersion":"1","labels":{}}}
def key(obj):
    return obj["kind"].lower() + "/" + obj["metadata"]["name"]
def create(obj):
    k = key(obj)
    if k=="pod/probe": state.pop("restarted",None)
    if k=="deployment/web": state.pop("allowed",None)
    assert k not in state
    obj["metadata"]["uid"] = "uid-" + k
    state[k] = obj
    if obj["kind"] == "Application":
        import yaml
        src = obj["spec"]["source"]
        assert src["path"] == obj["metadata"]["name"]
        for file in (Path("repo") / src["path"]).glob("*.yaml"):
            create(yaml.safe_load(file.read_text()))
    save()

if cmd == "git":
    if args[0]=="init":
        Path("repo/.git").mkdir(parents=True)
    else:
        assert args[:2]==["-C","repo"]
        op=args[2:]
        if op[0] in {"add","commit","rm"}:
            paths=op[op.index("--")+1:]
            prefix="lab-"+Path.cwd().name+"/"
            allowed={prefix+name+".yaml" for name in ("web","service","preflight","settings")}
            assert set(paths)==allowed or (op[0]!="add" and paths==[prefix+"settings.yaml"])
        if op[:2]==["remote","get-url"]:
            print(os.environ.get("REMOTE",os.environ["LAB_URL"]))
        elif op==["branch","--show-current"]: print("main")
        elif op[0]=="status": print(os.environ.get("DIRTY",""))
        elif op[0]=="ls-remote" and state.get("main"): print("rev refs/heads/main")
        elif op[0]=="push":
            state["main"]=True
            save()
        elif op[0]=="rm": (Path("repo")/op[-1]).unlink()
        elif op[0]=="diff": print("settings.yaml")
        elif op[0]=="rev-parse": print("rev")
        else: assert op[0] in {"remote","fetch","add","commit","merge","ls-remote","branch"}
    sys.exit()

assert cmd=="kubectl"
if args[0]=="-n": args=args[2:]
if "-n" in args:
    i=args.index("-n")
    del args[i:i+2]
op=args[0]
if op=="config": print(os.environ["CONTEXT"])
elif op=="create":
    obj=json.load(sys.stdin)
    if "--raw" in args:
        assert obj["deleteOptions"]["preconditions"]["uid"]=="pod-0"
        if not state.get("allowed"):
            print("disruption budget")
            sys.exit(1)
    else:
        create(obj)
        emit(obj)
elif op=="get":
    k=args[1].lower()
    if k in {"namespace","node"} and "--ignore-not-found" in args: k+="/"+args[2]
    if os.getenv("READ_ERROR")==k: sys.exit(7)
    if "--ignore-not-found" in args:
        if k in state: emit(state[k])
    elif k=="node": emit(state["node/"+args[2]])
    elif k=="pvc": print(state["persistentvolumeclaim/data"]["metadata"]["uid"])
    elif k=="deployment": print(state["deployment/web"]["metadata"]["uid"])
    elif k=="replicasets":
        emit({"items":[{"metadata":{"uid":"rs","ownerReferences":[{"controller":True,"uid":"uid-deployment/web"}]}}]})
    elif k=="pods":
        emit({"items":[{"metadata":{"uid":"pod-"+str(i),"name":"pod-"+str(i),
            "ownerReferences":[{"controller":True,"uid":"rs" if i>=0 else "foreign"}]}} for i in [-1,0,1]]})
    elif k=="pod" and args[2]=="bounded": print("Burstable")
    elif k=="pod" and args[2]=="placed": print(os.environ["WORKER"])
    elif k=="pod" and args[2]=="probe": print(int("restarted" in state))
    elif k=="pod" and args[2]=="crash": print("3" if not os.getenv("TIMEOUT") else "1")
    elif k=="pod" and args[2]=="missing": print("ErrImageNeverPull")
    elif k=="pod": assert args[2:4]==["crash","missing"]
    elif k=="endpointslice": emit({"items":[]})
    elif k=="cm": print(state["configmap/"+args[2]]["data"]["version"])
    elif k=="job/lab-sync-preflight":
        items=[state[x.lower()] for x in args[1:5]]
        for obj,n in zip(items,json.loads(os.getenv("TIMES","[1,2,3,4]"))):
            stamp=f"2026-01-01T00:00:0{n}Z"
            obj["metadata"]["creationTimestamp"]=stamp
            obj["status"]={"completionTime":stamp}
        emit({"items":items})
    elif k=="application": emit({})
    else: assert k in {"pvc,pod","events","configmap"}
elif op=="delete":
    raw=args[1].startswith("--raw=")
    if raw:
        prefix,ns,plural,name=args[1][6:].rsplit("/",3)
        kind=plural[:-1]
        api={"application":"apis/argoproj.io/v1alpha1","job":"apis/batch/v1",
             "deployment":"apis/apps/v1","poddisruptionbudget":"apis/policy/v1"}.get(kind,"api/v1")
        assert prefix=="/"+api+"/namespaces"
        assert ns==os.environ.get("TARGET_NS") and args[2:]==["-f","-"]
        target=kind+"/"+name
        body=json.load(sys.stdin)
        assert body["kind"]=="DeleteOptions" and body["apiVersion"]=="v1"
    else:
        target=args[1].lower()
    if os.getenv("SWAP")==target:
        state[target]={"metadata":{"name":target.split("/")[1],"uid":"foreign"}}
        save()
    if raw and body["preconditions"]["uid"]!=state[target]["metadata"]["uid"]:
        print("Conflict: UID changed",file=sys.stderr)
        sys.exit(1)
    del state[target]
    if os.getenv("AFTER_SWAP")==target:
        state[target]={"metadata":{"name":name,"uid":"replacement"}}
    save()
elif op=="patch":
    patch=json.loads(args[args.index("-p")+1])
    if args[1]=="node":
        meta=state["node/"+args[2]]["metadata"]
        if os.getenv("RACE") and patch[0]["path"].endswith("resourceVersion"):
            meta["labels"]["lab-zone"]="nowhere"
            save()
            sys.exit(7)
        for item in patch:
            path_key=item["path"].split("/")[-1]
            record=meta["labels"] if "/labels/" in item["path"] else meta
            if item["op"]=="test": assert record[path_key]==item["value"]
            elif item["op"]=="remove": del record[path_key]
            else: record[path_key]=item["value"]
    elif args[1]=="pdb": state["allowed"]=True
    elif args[1]=="configmap": state["configmap/"+args[2]]["data"]=patch["data"]
    elif args[1]=="application":
        policy=patch["spec"]["syncPolicy"]["automated"]
        if policy["prune"]: del state["configmap/lab-drift-settings"]
        else: state["configmap/lab-drift-settings"]["data"]["version"]="v1"
    else: assert args[1]=="service"
    save()
elif op=="wait":
    if "pod/placed" in args and "--for=condition=Ready" in args:
        labels=state["node/"+os.environ["WORKER"]]["metadata"]["labels"]
        assert labels["lab-zone"]=="nowhere" and "dq-placement-owner" in labels
        if os.getenv("FAIL_READY"):
            print("simulated Ready failure after patch",file=sys.stderr)
            sys.exit(7)
    if "--for=delete" in args: assert args[-2] not in state
elif op=="exec":
    if "rm" in args and "/tmp/live" in args:
        state["restarted"]=True
        save()
    elif "web" in args: print("lab-network")
    elif "printenv" in args: print("first")
    elif "/settings/message" in args: print("second")
    elif "/data/marker" in args: print("preserved-volume")
    elif "bounded" in args:
        if os.getenv("CPU_FAIL"):
            sys.exit(7 if "&&" in args[-1] else 0)
        if os.getenv("MEM_FAIL"): sys.exit(8)
        print(os.getenv("LIMITS","5000 100000\n33554432"))
elif op=="logs": print("configuration-missing")
else: assert op in {"annotate","rollout"}
"""


class Workstation:
    def __init__(self, home, profile):
        self.home = home
        self.path = home / "state.json"
        lab = {"profile": profile, "id": "a" * 24}
        namespace = Runtime.namespace(lab)
        node = "dq-lab-1234567890-control-plane"
        worker = "dq-lab-1234567890-worker"
        url = f"http://gitea-{lab['id']}:3000/rail/station.git"
        self.env = dict(
            HOME=str(home),
            PATH=str(home / "bin"),
            DQ_APP_IMAGE="fixture:v1",
            KUBECONFIG="/run/dq/kubeconfig",
            DQ_NAMESPACE=namespace,
            DQ_NODE_NAME=node,
            WORKER=worker,
            LAB_URL=url,
            CONTEXT="kind-dq-lab-1234567890",
            PYTHONDONTWRITEBYTECODE="1",
        )
        tools = home / "bin"
        tools.mkdir()
        for name in "bash dirname jq grep python3".split():
            (tools / name).symlink_to(
                sys.executable if name == "python3" else shutil.which(name)
            )
        for name, script in {
            "git": CLI,
            "kubectl": CLI,
            "sleep": "pass",
            "seq": "print(1)",
        }.items():
            tool = tools / name
            tool.write_text("#!" + sys.executable + "\n" + script)
            tool.chmod(0o700)
        self.save(
            {
                kind + "/" + name: {
                    "metadata": {
                        "name": name,
                        "uid": "uid-" + name,
                        "labels": {},
                        "resourceVersion": "1",
                    }
                }
                for kind, name in [
                    ("namespace", namespace),
                    ("node", node),
                    ("node", worker),
                ]
            }
        )
        if profile == "gitops":
            argo = "dq-platform-" + lab["id"]
            self.save(
                {
                    **self.state(),
                    "namespace/" + argo: {
                        "metadata": {
                            "name": argo,
                            "labels": {
                                "devops-quests": "true",
                                "devops-quests.installation": "1234567890",
                            },
                        }
                    },
                }
            )
        (home / "quest").mkdir()
        (home / "quest/platform.env").write_text(f"export GIT_URL={url}\n")
        (home / ".state").mkdir()
        (home / ".state/lab-images.json").write_text('{"diagnostic":{"tag":"local"}}')
        runtime = SimpleNamespace(
            root=home,
            images={"lab_tools": "tools", "lab_nginx": "nginx"},
            namespace=Runtime.namespace,
            profile=yaml.safe_load((ROOT / "labs/profiles.yaml").read_text())[profile],
        )
        (home / "labs").symlink_to(ROOT / "labs", target_is_directory=True)

        def install(run, script):
            subprocess.run(
                ["bash", "-e", "-c", script],
                env={"PATH": "/usr/bin:/bin", "HOME": str(home)},
                cwd=home,
                check=True,
            )

        runtime.exec = install
        LabRuntime.install_examples(runtime, lab)

    def save(self, data):
        self.path.write_text(json.dumps(data))

    def state(self):
        return json.loads(self.path.read_text())

    def call(self, name, stage, ok=True, **env):
        result = subprocess.run(
            ["bash", self.home / f"lab/examples/{name}/{stage}.sh"],
            env={
                **self.env,
                "TARGET_NS": "lab-" + name
                if name in SHORT
                else self.env["DQ_NAMESPACE"],
                **env,
            },
            cwd=self.home,
            capture_output=True,
            text=True,
            timeout=45,
        )
        assert (result.returncode == 0) == ok, result.stdout + result.stderr
        return result


SHORT = "probes placement resources networking storage configuration disruption troubleshooting".split()


@pytest.mark.parametrize("name", SHORT)
def test_owned_lifecycle(tmp_path, name):
    lab = Workstation(tmp_path, "kubernetes")
    lab.call(name, "cleanup")
    lab.call(name, "run")
    lab.call(name, "check")
    lab.call(name, "run", False)
    lab.call(name, "cleanup")
    lab.call(name, "run")
    lab.call(name, "check")
    assert "namespace/lab-" + name in lab.state()


@pytest.mark.parametrize("name", SHORT + ["sync", "drift"])
def test_foreign_context(tmp_path, name):
    lab = Workstation(tmp_path, "kubernetes" if name in SHORT else "gitops")
    for stage in ("run", "check", "cleanup"):
        lab.call(name, stage, False, CONTEXT="kind-dq-lab-0000000000")
    assert (tmp_path / "trace").read_text().splitlines() == [
        "kubectl config current-context"
    ] * 3


@pytest.mark.parametrize("prior", [None, "east", ""])
@pytest.mark.parametrize("fail", [False, True])
def test_restore_label(tmp_path, prior, fail):
    lab = Workstation(tmp_path, "kubernetes")
    worker = "node/" + lab.env["WORKER"]
    state = lab.state()
    if prior is not None:
        state[worker]["metadata"]["labels"]["lab-zone"] = prior
    lab.save(state)
    lab.call("placement", "run")
    result = lab.call("placement", "check", not fail, FAIL_READY="1" if fail else "")
    if fail:
        assert result.returncode == 7
        assert "simulated Ready failure after patch" in result.stderr
    trace = (tmp_path / "trace").read_text()
    assert trace.count("patch node ") == 2
    assert (
        trace.index("patch node ")
        < trace.index("--for=condition=Ready")
        < trace.rindex("patch node ")
    )
    assert lab.state()[worker] == state[worker]


def test_foreign_namespace_and_replacement(tmp_path):
    lab = Workstation(tmp_path, "kubernetes")
    original = lab.state()
    foreign = {"metadata": {"name": "data", "uid": "foreign"}}
    state = {**original, "namespace/lab-storage": foreign}
    lab.save(state)
    for action in ("run", "check", "cleanup"):
        lab.call("storage", action, False)
        assert lab.state() == state
    lab.save(original)
    lab.call("storage", "run")
    state = lab.state()
    state["persistentvolumeclaim/data"] = foreign
    lab.save(state)
    for action in ("check", "cleanup"):
        lab.call("storage", action, False)
        assert lab.state() == state


def test_gitops_clean_start_and_isolation(tmp_path):
    lab = Workstation(tmp_path, "gitops")
    for name in ("sync", "drift"):
        lab.call(name, "run")
        lab.call(name, "check")
    for name in ("sync", "drift"):
        lab.call(name, "run", False)
        lab.call(name, "cleanup")
        lab.call(name, "run")
        lab.call(name, "check")
    lab.call("drift", "cleanup")
    lab.call("sync", "check")


def test_gitops_wrong_source_and_ownership(tmp_path):
    lab = Workstation(tmp_path, "gitops")
    lab.call("drift", "run")
    for env in ({"REMOTE": "foreign"}, {"DIRTY": "modified"}):
        lab.call("sync", "run", False, **env)
        lab.call("drift", "check", False, **env)
        assert lab.state()["configmap/lab-drift-settings"]["data"]["version"] == "v1"
    state = lab.state()
    state["configmap/lab-drift-settings"]["metadata"]["annotations"] = {}
    lab.save(state)
    for stage in ("check", "cleanup"):
        lab.call("drift", stage, False)
        assert state == lab.state()


def test_limits_and_diagnostic_failure(tmp_path):
    lab = Workstation(tmp_path, "kubernetes")
    lab.call("resources", "run")
    lab.call("resources", "check", False, CPU_FAIL="1")
    lab.call("resources", "check", False, MEM_FAIL="1")
    lab.call("resources", "check", False, LIMITS="10000 100000\n33554432")
    lab.call("troubleshooting", "run")
    lab.call("troubleshooting", "check", False, TIMEOUT="1")
    assert "get pod crash missing -o yaml" in (tmp_path / "trace").read_text()


@pytest.mark.parametrize("name", ["probes", "sync"])
def test_verify_environment_before_mutating(tmp_path, name):
    lab = Workstation(tmp_path, "kubernetes" if name == "probes" else "gitops")
    old = lab.state()
    for env in (
        {"KUBECONFIG": "/other"},
        {"DQ_NODE_NAME": ""},
        {"DQ_NAMESPACE": "dq-" + "b" * 24},
        {"READ_ERROR": "namespace/" + lab.env["DQ_NAMESPACE"]},
    ):
        lab.call(name, "run", False, **env)
        assert lab.state() == old
    trace = (tmp_path / "trace").read_text()
    assert "create" not in trace and "git " not in trace


def test_keep_other_objects_and_refuse_api_failure(tmp_path):
    lab = Workstation(tmp_path, "kubernetes")
    lab.call("probes", "run")
    state = lab.state()
    state["configmap/notes"] = {"metadata": {"name": "notes"}}
    lab.save(state)
    lab.call("probes", "cleanup", False, READ_ERROR="pod/probe")
    assert lab.state() == state
    lab.call("probes", "cleanup")
    state.pop("pod/probe")
    assert lab.state() == state


def test_foreign_application_and_tracked_object(tmp_path):
    lab = Workstation(tmp_path, "gitops")
    lab.call("drift", "run")
    state = lab.state()
    app = state["application/lab-drift"]
    app["status"] = {
        "resources": [
            {"kind": "ConfigMap", "name": "notes", "namespace": lab.env["DQ_NAMESPACE"]}
        ]
    }
    lab.save(state)
    lab.call("drift", "check", False)
    assert lab.state() == state
    app["spec"]["source"]["path"] = "learner"
    lab.save(state)
    lab.call("drift", "cleanup", False)
    assert lab.state() == state


def test_failed_patch_will_not_undo_someone_elses_label(tmp_path):
    lab = Workstation(tmp_path, "kubernetes")
    lab.call("placement", "run")
    lab.call("placement", "check", False, RACE="yes")
    labels = lab.state()["node/" + lab.env["WORKER"]]["metadata"]["labels"]
    assert labels == {"lab-zone": "nowhere"}


def test_public_diagnosis_and_lab_routes():
    catalog = Catalog()
    markers = {
        "kubernetes-4": ("app=stable", "app=quarantine"),
        "kubernetes-8": ("spec.nodeName", "FailedScheduling", "lab-zone"),
        "kubernetes-9": ("objects.yaml.in", "Guaranteed", "33554432", "cpu.max"),
        "kubernetes-10": ("lab-networking",),
        "kubernetes-11": ("volumeBindingMode", "WaitForFirstConsumer", "unknown-rail"),
        "kubernetes-12": ("worker", "relay", "subPath"),
        "kubernetes-17": (
            'jq "{identities,pools}"',
            "app:.metadata.labels.app",
            "deleteOptions.preconditions.uid",
        ),
        "kubernetes-20": (
            "kubectl logs deployment/route-worker -c worker --previous",
            "app=route-worker",
        ),
        "cicd-gitops-3": ("get application lab-sync", "lab-sync-preflight"),
        "cicd-gitops-8": ("get application lab-drift", "lab-drift-settings"),
    }
    for key, tokens in markers.items():
        guide = catalog.guide(key)
        assert set(guide["content"]) == {"ru", "en", "pl", "es", "de"}
        for lang, text in guide["content"].items():
            for token in (
                *tokens,
                "bash cleanup.sh",
                "cd ~/lab/examples/" + guide["example"],
            ):
                assert token in text, (key, lang, token)
            if key == "kubernetes-17":
                diagnostic = text.split(
                    "{#maintenance-pools-resources-and-sibling}", 1
                )[1].split("\n###", 1)[0]
                assert all(t in diagnostic for t in tokens)
            if key == "kubernetes-11":
                diagnostic = text.split("{#claim-binding-and-pod-reference}", 1)[
                    1
                ].split("\n###", 1)[0]
                assert all(t in diagnostic for t in tokens)
            if key.startswith("cicd-gitops-"):
                assert text.index("bash cleanup.sh") < text.index("cd ~/lab/examples/")


def test_foreign_argocd_namespace(tmp_path):
    lab = Workstation(tmp_path, "gitops")
    state = lab.state()
    state["namespace/dq-platform-" + "a" * 24]["metadata"]["labels"][
        "devops-quests.installation"
    ] = "b" * 10
    lab.save(state)
    for action in ("run", "cleanup", "check"):
        result = lab.call("sync", action, False)
        assert "different installation" in result.stderr
        assert state == lab.state()
    assert "git " not in (tmp_path / "trace").read_text()


@pytest.mark.parametrize(
    "name,action,key",
    [
        ("storage", "cleanup", "persistentvolumeclaim/data"),
        ("storage", "check", "pod/writer"),
        ("sync", "cleanup", "application/lab-sync"),
        ("drift", "cleanup", "configmap/lab-drift-settings"),
    ],
)
def test_uid_replacement_between_read_and_delete(tmp_path, name, action, key):
    lab = Workstation(tmp_path, "gitops" if name != "storage" else "kubernetes")
    lab.call(name, "run")
    result = lab.call(name, action, False, SWAP=key)
    assert "Conflict: UID changed" in result.stderr
    assert lab.state()[key]["metadata"]["uid"] == "foreign"
    assert all(
        "delete --raw=" in line
        for line in (tmp_path / "trace").read_text().splitlines()
        if "delete " in line
    )


@pytest.mark.parametrize("file", ["notes.yaml", "settings.yaml"])
def test_unexpected_manifest_never_published(tmp_path, file):
    lab = Workstation(tmp_path, "gitops")
    initial = lab.state()
    path = tmp_path / "lab/examples/short-manifests" / file
    text = "apiVersion: v1\nkind: ConfigMap\nmetadata: {name: notes}\n"
    path.write_text(text)
    result = lab.call("sync", "run", False)
    assert "manifest" in result.stderr
    assert path.read_text() == text
    assert "git " not in (tmp_path / "trace").read_text()
    assert lab.state() == initial


@pytest.mark.parametrize(
    "name,key", [("probes", "pod/probe"), ("sync", "application/lab-sync")]
)
def test_new_uid_during_cleanup_wait(tmp_path, name, key):
    lab = Workstation(tmp_path, "gitops" if name == "sync" else "kubernetes")
    lab.call(name, "run")
    result = lab.call(name, "cleanup", False, AFTER_SWAP=key)
    assert "Resource replaced during deletion" in result.stderr
    assert lab.state()[key]["metadata"]["uid"] == "replacement"
    assert (tmp_path / "trace").read_text().count("delete --raw=") == 1
