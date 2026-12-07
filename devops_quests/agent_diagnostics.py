"""Fixed diagnostic operations. This source is run inside the owned workstation."""

import base64
import contextlib
import json
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys
import tempfile

LIMIT = 32768
MARKER = "\n[truncated]"
SENSITIVE = re.compile(
    r"(?i)(?:^\.|credential|(?:^|[-_.])(?:env|secret|token|key|password|auth)(?:$|[-_.])"
    r"|kubeconfig|tfstate|id_rsa|id_ed25519|\.(?:pem|p12|pfx|key|tfvars)$)"
)
PRIVATE = re.compile(
    r"(?i)(?:password|passwd|secret|credential|token|api[-_ ]?key|private[-_ ]?key|"
    r"authorization|bearer\s+|://[^\s/@:]+:[^\s/@]+@|\bdqa_|\bgh[pousr]_|\bAKIA[A-Z0-9]{16})"
)


def clean(text):
    if re.search(r"-----BEGIN [^-]+-----", text):
        return "[sensitive output omitted]"
    return "\n".join(
        "[sensitive line omitted]" if PRIVATE.search(line) else line
        for line in text.split("\n")
    )


def bounded(text):
    raw = text.encode("utf-8")
    if len(raw) > LIMIT:
        return raw[: LIMIT - len(MARKER)].decode("utf-8", "ignore") + MARKER
    return text


@contextlib.contextmanager
def directory(root, parts=()):
    # Walk by directory descriptor; a rename or symlink swap cannot redirect a read.
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(root, flags)
    try:
        for part in parts:
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def read_at(fd, name, limit):
    child = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    with os.fdopen(child, "rb") as file:
        details = os.fstat(file.fileno())
        if not stat.S_ISREG(details.st_mode) or details.st_nlink != 1:
            raise ValueError("Not a regular workspace file.")
        return file.read(limit)


def entries(fd, depth, prefix, found):
    with os.scandir(fd) as children:
        for child in children:
            if len(found) >= 200:
                return
            if SENSITIVE.search(child.name) or PRIVATE.search(child.name):
                continue
            relative = prefix + child.name
            if child.is_dir(follow_symlinks=False):
                found.append(relative + "/")
                if depth > 1:
                    try:
                        with directory(
                            f"/proc/self/fd/{fd}/.", (child.name,)
                        ) as nested:
                            entries(nested, depth - 1, relative + "/", found)
                    except OSError:
                        pass
            elif child.is_file(follow_symlinks=False):
                found.append(relative)


def command(argv, fd, environment):
    # A file-backed pipe is unnecessary; cap consumption before collecting output.
    with subprocess.Popen(
        argv,
        cwd=f"/proc/self/fd/{fd}",
        pass_fds=(fd,),
        env=environment,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    ) as process:
        try:
            raw = process.stdout.read(LIMIT + 1)
        except BaseException:
            process.kill()
            raise
        if len(raw) > LIMIT:
            process.kill()
            return raw[:LIMIT].decode("utf-8", "replace") + MARKER
        if process.wait():
            raise ValueError("Diagnostic unavailable in this sandbox.")
        return raw.decode("utf-8", "replace")


def inventory(fd):
    # Read the supplied static INI inventory as data; do not load Ansible plugins.
    groups = {}
    group = "ungrouped"
    for line in read_at(fd, "inventory.ini", LIMIT).decode("utf-8").splitlines():
        line = line.strip()
        if line.startswith("[") and line.endswith("]"):
            group = line[1:-1]
        elif line and not line.startswith(("#", ";")) and ":" not in group:
            name = line.split()[0]
            if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", name):
                groups.setdefault(group, []).append(name)
    return json.dumps(groups)


def state_addresses(fd):
    state = json.loads(read_at(fd, "terraform.tfstate", 2 * 1024 * 1024))
    addresses = []
    for resource in state.get("resources", []):
        fields = [
            resource.get("module"),
            "data" if resource.get("mode") == "data" else None,
            resource["type"],
            resource["name"],
        ]
        addresses.append(".".join(value for value in fields if value))
    return "\n".join(sorted(addresses))


def helm_metadata(view, output):
    rows = json.loads(output)
    if view == "status":
        return json.dumps(
            {
                "name": rows.get("name"),
                "namespace": rows.get("namespace"),
                "version": rows.get("version"),
                "status": rows.get("info", {}).get("status"),
            }
        )
    return json.dumps(
        [
            {
                key: row.get(key)
                for key in ("revision", "updated", "status", "chart", "app_version")
            }
            for row in rows
        ]
    )


def git_diagnostic(view, fd, env):
    options = {
        "git_status": ["status", "--short", "--branch", "--ignore-submodules=all"],
        "git_log": ["log", "-n", "10", "--oneline", "--no-show-signature"],
        "git_diff": [
            "diff",
            "--no-ext-diff",
            "--no-textconv",
            "--ignore-submodules=all",
        ],
    }
    # Commands run against an isolated metadata snapshot with no local config.
    # Only ordinary single-directory repositories are supported.
    with tempfile.TemporaryDirectory() as metadata:
        with directory(f"/proc/self/fd/{fd}/.", (".git",)) as repo:
            copy_git_data(repo, Path(metadata), 16 * 1024 * 1024)
        return command(
            [
                "/usr/bin/git",
                "--no-optional-locks",
                f"--git-dir={metadata}",
                "--work-tree=.",
                "-c",
                "core.hooksPath=/dev/null",
                "-c",
                "core.fsmonitor=false",
                *options[view],
            ],
            fd,
            env,
        )


def copy_git_data(fd, destination, budget, top=True):
    allowed = {"HEAD", "index", "packed-refs", "refs", "objects"}
    with os.scandir(fd) as children:
        for child in children:
            if (
                top
                and child.name not in allowed
                or child.name in {"info", "logs", "alternates"}
            ):
                continue
            if not re.fullmatch(r"[A-Za-z0-9_.-]+", child.name):
                raise ValueError("Unsupported Git repository layout.")
            target = destination / child.name
            if child.is_dir(follow_symlinks=False):
                target.mkdir()
                with directory(f"/proc/self/fd/{fd}/.", (child.name,)) as nested:
                    budget = copy_git_data(nested, target, budget, top=False)
            else:
                data = read_at(fd, child.name, budget + 1)
                budget -= len(data)
                if budget < 0:
                    raise ValueError(
                        "Git repository exceeds the diagnostic size limit."
                    )
                target.write_bytes(data)
    return budget


def execute(payload):
    root, tool, args = (payload[key] for key in ("root", "tool", "args"))
    parts = args.get("path", args.get("subdir", ".")).split("/")
    parts = [part for part in parts if part != "."]
    with directory(root, parts[:-1] if tool == "read_file" else parts) as fd:
        if tool == "list_files":
            found = []
            entries(
                fd, args["max_depth"], "/".join(parts) + "/" if parts else "", found
            )
            return "\n".join(sorted(found))
        if tool == "read_file":
            raw = read_at(fd, parts[-1], LIMIT + 1)
            lines = raw.decode("utf-8", "replace").splitlines()
            start = args["start_line"]
            result = "\n".join(
                f"{n}: {line}"
                for n, line in enumerate(lines[start - 1 : args["end_line"]], start)
            )
            return result + (MARKER if len(raw) > LIMIT else "")
        env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": "/nonexistent",
            "LANG": "C.UTF-8",
            "KUBECONFIG": "/run/dq/kubeconfig",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "HELM_PLUGINS": "/nonexistent",
            "HELM_CACHE_HOME": "/tmp",
        }
        view = args["view"]
        if tool == "inspect_workspace_tools":
            if view.startswith("git_"):
                return git_diagnostic(view, fd, env)
            if view == "ansible_inventory":
                return inventory(fd)
            if view == "tofu_state":
                return state_addresses(fd)
        output = "\n".join(command(argv, fd, env) for argv in payload["commands"])
        return (
            helm_metadata(view, output)
            if tool == "inspect_helm" and view != "list"
            else output
        )


def timed_out(signum, frame):
    raise TimeoutError("Diagnostic timed out.")


if __name__ == "__main__":
    signal.signal(signal.SIGALRM, timed_out)
    signal.alarm(18)
    try:
        result = execute(json.loads(base64.b64decode(sys.argv[1])))
        print(bounded(clean(result)), end="")
    except (OSError, ValueError, UnicodeError, KeyError):
        print("Diagnostic unavailable or path is outside the permitted workspace.")
        sys.exit(1)
