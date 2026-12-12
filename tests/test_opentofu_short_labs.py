"""Exercise the published scripts on disposable copies, without external providers."""

import os
import shutil
import subprocess

import pytest

from devops_quests.catalog import ROOT, Catalog

LABS = ROOT / "labs/examples/opentofu"
ARTIFACTS = {
    "hcl": "example.tfplan invalid.log",
    "state": "drift.tfplan drift.log state.json",
    "locking": "lock-ready first.log competing.log",
    "lifecycle": "before.out replace.tfplan plan.json",
    "module": "",
    "module-fleet": "addresses.out",
    "addresses": "before.out move.tfplan plan.json",
}


def run(folder, script, *, ok=True):
    result = subprocess.run(
        ["bash", script + ".sh"],
        cwd=folder,
        env={
            "HOME": str(folder.parent),
            "CHECKPOINT_DISABLE": "1",
            "PATH": f"{folder.parent}/bin:{os.environ['PATH']}",
        },
        text=True,
        capture_output=True,
        timeout=40,
    )
    assert (result.returncode == 0) == ok, result.stdout + result.stderr
    return result.stdout


def stub(tmp_path, body):
    binary = tmp_path / "bin/tofu"
    binary.parent.mkdir()
    binary.write_text("#!/bin/bash\nset -eu\n" + body)
    binary.chmod(0o755)


@pytest.mark.parametrize("name", ARTIFACTS)
def test_cleanup_preserves_learner_files(tmp_path, name):
    folder = shutil.copytree(LABS / name, tmp_path / name)
    stub(tmp_path, 'test "$*" = "destroy -auto-approve -input=false"')
    personal = ["learner.tfvars.json", "other.tfplan", "other.log", "my.out"]
    artifacts = ARTIFACTS[name].split()
    for path in personal + artifacts:
        (folder / path).write_bytes(b"keep\n")
    run(folder, "cleanup")
    for path in personal:
        assert (folder / path).read_bytes() == b"keep\n"
    assert not any((folder / path).exists() for path in artifacts)


@pytest.mark.parametrize(
    "before,after,applied",
    [
        (None, "new", False),
        ("", "new", False),
        ("   ", "new", False),
        ("stale", "new", False),
        ("old", "old", True),
        ("old", "", True),
        ("old", "read-error", True),
        ("old", "new", True),
    ],
)
def test_lifecycle_requires_two_observed_ids(tmp_path, before, after, applied):
    folder = shutil.copytree(LABS / "lifecycle", tmp_path / "lab")
    if before is not None:
        (folder / "before.out").write_text(before)
    (folder / "after").write_text(after)
    stub(
        tmp_path,
        """case "$1" in
      show) echo '{"resource_changes":[{"change":{"actions":["create","delete"]}}]}' ;;
      apply) touch applied ;;
      output)
        if [[ ! -e applied ]]; then echo old; exit 0; fi
        cat after
        ! grep -q read-error after ;;
    esac""",
    )
    run(folder, "check", ok=before == "old" and after == "new")
    assert (folder / "applied").exists() == applied


def test_lock_conflict_is_visible_and_specific(tmp_path):
    folder = shutil.copytree(LABS / "locking", tmp_path / "lab")
    stub(tmp_path, 'test "$*" = "plan -lock-timeout=1s -detailed-exitcode"')
    log = folder / "competing.log"
    log.write_text("Error acquiring the state lock\nOperation: OperationTypeApply\n")
    output = run(folder, "check")
    assert "Error acquiring the state lock" in output and "OperationTypeApply" in output
    log.write_text("Error acquiring the state lock\nOperation: OperationTypePlan\n")
    run(folder, "check", ok=False)


@pytest.fixture
def local_lab(tmp_path):
    # Only built-in terraform_data and local state. No provider downloads.
    if not shutil.which("tofu"):
        pytest.skip("OpenTofu required for the local state transitions")

    def copy(name):
        return shutil.copytree(LABS / name, tmp_path / name)

    return copy


@pytest.mark.parametrize(
    "name", ["hcl", "module", "module-fleet", "lifecycle", "addresses"]
)
def test_local_repeat_and_extra_address_check(local_lab, name):
    folder = local_lab(name)
    original = (folder / "main.tf").read_bytes()
    for attempt in range(2):
        run(folder, "run")
        run(folder, "check")
        if name == "addresses" and attempt == 0:
            run(folder, "check", ok=False)
        run(folder, "cleanup")
        assert (folder / "main.tf").read_bytes() == original


def test_saved_input_is_reusable(local_lab):
    folder = local_lab("hcl")
    settings = folder / "learner.tfvars.json"
    settings.write_text('{"environment":"test"}')
    run(folder, "run")
    run(folder, "check")
    run(folder, "cleanup")
    assert settings.read_text() == '{"environment":"test"}'
    # Make the saved values the input of the next apply.
    settings.rename(folder / "learner.auto.tfvars.json")
    assert "test/api" in run(folder, "run")
    run(folder, "cleanup")


def test_interrupted_move_and_custom_config(local_lab):
    folder = local_lab("addresses")
    main = folder / "main.tf"
    original = main.read_bytes()
    run(folder, "run")
    # Simulate interruption after switching the configuration, before planning.
    shutil.copyfile(folder / "renamed.tf.example", main)
    run(folder, "cleanup")
    assert main.read_bytes() == original
    run(folder, "run")
    custom = original + b"\n# learner change\n"
    main.write_bytes(custom)
    run(folder, "check", ok=False)
    assert main.read_bytes() == custom
    run(folder, "cleanup", ok=False)
    assert main.read_bytes() == custom


@pytest.mark.parametrize("name", ["hcl", "module", "module-fleet"])
def test_root_output_cannot_hide_wrong_resources(local_lab, name):
    folder = local_lab(name)
    main = folder / "main.tf"
    code = main.read_text()
    if name == "hcl":
        code = code.replace("for_each = local.active", "for_each = var.services")
        code = code.replace(
            "=> value.output", "=> value.output if var.services[key].enabled"
        )
    elif name == "module":
        (folder / "modules/service/outputs.tf").unlink()
        code = code.replace("module.api.name", '"api"')
    else:
        code = code.replace("each.key", '"api"').replace(
            "key => value.name", "key => key"
        )
    assert code != main.read_text()
    main.write_text(code)
    run(folder, "run")
    run(folder, "check", ok=False)


def test_open_guide_diagnostics_in_all_languages():
    catalog = Catalog()
    for lang in catalog.resources.languages:
        helm = catalog.guide("helm-8")["content"][lang]
        values = helm.split("{#upgrade-stored-values-and-chart-inputs}")[1].split(
            "###"
        )[0]
        assert "helm get values board -o json" in values
        assert "helm get values board --all -o json" in values
        assert all(
            key in values for key in ("8080", "9090", "readinessPort", "routeMessage")
        )
        rollout = helm.split("{#upgrade-workload-rollout-readiness}")[1].split("###")[0]
        assert "kubectl rollout status deployment/board --timeout=3s" in rollout
        assert "data.features" in catalog.guide("helm-3")["content"][lang]
        state = catalog.guide("terraform-3")["content"][lang]
        handover = next(line for line in state.splitlines() if "release-30" in line)
        assert "worker" in handover and "relay" in handover
        assert "competing.log" in catalog.guide("terraform-4")["content"][lang]
        assert '["create","delete"]' in catalog.guide("terraform-6")["content"][lang]
