"""Stateless, bearer-authenticated MCP diagnostics for one active sandbox."""

import asyncio
import base64
from collections import deque
import contextlib
import json
from pathlib import Path
import re
import shlex
import subprocess
import time
import weakref

from aiohttp import web

from .agent_diagnostics import PRIVATE, SENSITIVE, bounded, clean

VERSIONS = {"2025-06-18", "2025-03-26", "2024-11-05"}
DEFAULT_VERSION = "2025-03-26"
DEFAULT_TIMEOUT = 20
MAX_OUTPUT_BYTES = 32768
CHALLENGE = {"WWW-Authenticate": 'Bearer realm="devops-quests-mcp"'}
INSTRUCTIONS = "Use read-only diagnostics to explain root causes and guide the learner without spoiling unrevealed hints."
SOURCE = Path(__file__).with_name("agent_diagnostics.py").read_text()
LABEL = r"[a-z0-9](?:[-a-z0-9]{0,61}[a-z0-9])?"
RESOURCE_NAME = r"[a-z0-9](?:[-a-z0-9.]{0,251}[a-z0-9])?"
DOCKER_NAME = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}"
KINDS = (
    "pod",
    "deployment",
    "service",
    "replicaset",
    "statefulset",
    "daemonset",
    "ingress",
    "configmap",
    "pvc",
    "job",
    "cronjob",
    "networkpolicy",
    "serviceaccount",
    "role",
    "rolebinding",
)
WORKSPACE_COMMANDS = {
    "git_status": [],
    "git_log": [],
    "git_diff": [],
    "ansible_inventory": [],
    "tofu_state": [],
    "processes": [["/usr/bin/ps", "-eo", "pid,ppid,user,stat,comm"]],
    "sockets": [["/usr/bin/ss", "-tuln"]],
    "network": [["/usr/bin/ip", "-brief", "addr"], ["/usr/bin/ip", "route"]],
}


def tool(name, description, required=(), /, **properties):
    return {
        "name": name,
        "description": description,
        "inputSchema": {
            "type": "object",
            "properties": properties,
            "required": list(required),
            "additionalProperties": False,
        },
    }


STRING = {"type": "string"}
INT = {"type": "integer"}
TOOLS = {
    item["name"]: item
    for item in (
        tool("get_context", "Read the active stage and revealed hints."),
        tool(
            "list_files",
            "List files in the sandbox workspace.",
            path=STRING,
            max_depth=INT,
        ),
        tool(
            "read_file",
            "Read a bounded slice of a workspace text file.",
            ("path",),
            path=STRING,
            start_line=INT,
            end_line=INT,
        ),
        tool(
            "inspect_kubernetes",
            "Inspect namespaced Kubernetes resources.",
            ("view",),
            view={"enum": ["summary", "events", "describe", "logs"]},
            resource_type={"enum": KINDS},
            name=STRING,
            container=STRING,
            namespace=STRING,
            tail_lines=INT,
        ),
        tool(
            "inspect_helm",
            "Inspect Helm release metadata.",
            ("view",),
            view={"enum": ["list", "status", "history"]},
            release=STRING,
            namespace=STRING,
        ),
        tool(
            "inspect_docker",
            "Inspect this sandbox's nested Docker daemon.",
            ("view",),
            view={"enum": ["ps", "images", "logs", "state"]},
            container=STRING,
            tail_lines=INT,
        ),
        tool(
            "inspect_workspace_tools",
            "Inspect local workspace and network state.",
            ("view",),
            view={"enum": list(WORKSPACE_COMMANDS)},
            subdir=STRING,
        ),
    )
}


class InvalidParams(ValueError):
    pass


def target_params(data):
    if not isinstance(data, dict):
        raise ValueError("error.request")
    kind, identifier = data.get("target_kind"), data.get("target_id")
    if (
        kind not in ("quest", "lab")
        or not isinstance(identifier, str)
        or not re.fullmatch(r"[a-f0-9]{24}", identifier)
    ):
        raise ValueError("error.request")
    return kind, identifier


def arguments(name, value):
    if not isinstance(name, str) or name not in TOOLS:
        raise InvalidParams("Unknown diagnostic tool.")
    schema = TOOLS[name]["inputSchema"]
    properties = schema["properties"]
    if (
        not isinstance(value, dict)
        or value.keys() - properties.keys()
        or set(schema["required"]) - value.keys()
    ):
        raise InvalidParams("Invalid diagnostic arguments.")
    for key, item in value.items():
        rule = properties[key]
        if (
            "enum" in rule
            and item not in rule["enum"]
            or rule.get("type") == "integer"
            and type(item) is not int
            or rule.get("type") == "string"
            and not isinstance(item, str)
        ):
            raise InvalidParams("Invalid diagnostic argument type or value.")
    return value


def checked_name(value, pattern):
    if not re.fullmatch(pattern, value) or PRIVATE.search(value):
        raise InvalidParams("Invalid resource name.")
    return value


def relative(value):
    parts = value.split("/")
    if (
        not value
        or len(value) > 256
        or any(
            not part
            or part == ".."
            or "\x00" in part
            or part != "."
            and (SENSITIVE.search(part) or PRIVATE.search(part))
            for part in parts
        )
    ):
        raise InvalidParams("Use a non-sensitive path relative to the workspace.")
    return value


class RateLimit:
    def __init__(self, maximum):
        self.maximum = maximum
        self.requests = {}
        self.sweep = 0

    def check(self, key):
        now = time.monotonic()
        if now >= self.sweep:
            self.requests = {k: q for k, q in self.requests.items() if q[-1] > now - 60}
            self.sweep = now + 60
        queue = self.requests.setdefault(key, deque())
        while queue and queue[0] <= now - 60:
            queue.popleft()
        if len(queue) >= self.maximum:
            raise web.HTTPTooManyRequests(headers={"Retry-After": "60"})
        queue.append(now)


def rpc(identifier, *, result=None, code=None, message=None, status=200):
    response = {"jsonrpc": "2.0", "id": identifier}
    if code is None:
        response["result"] = result
    else:
        response["error"] = {"code": code, "message": message}
    return web.json_response(response, status=status)


class AgentMCP:
    def __init__(self, store, catalog, engine, labs, version):
        self.store, self.catalog, self.engine, self.labs = store, catalog, engine, labs
        self.version = version
        self.usage = RateLimit(60)
        self.issuance = RateLimit(20)
        self.slots = weakref.WeakValueDictionary()

    def owned_target(self, user, kind, identifier):
        return (
            self.store.run(identifier, user)
            if kind == "quest"
            else self.store.lab(identifier, user)
        )

    def live_target(self, user, kind, identifier):
        target = self.owned_target(user, kind, identifier)
        if not target:
            raise web.HTTPNotFound()
        if kind == "quest":
            if target["mode"] == "exam":
                raise PermissionError("error.exam_agent")
            if (
                target["status"] != "active"
                or identifier in self.engine.preparing
                or self.store.clock() - target["activity"] >= 1800
                or target["deadline"]
                and self.store.clock() >= target["deadline"]
            ):
                raise ValueError("error.agent_target")
        elif (
            not self.labs
            or target["status"] != "running"
            or identifier in self.labs.tasks
        ):
            raise ValueError("error.agent_target")
        return target

    def target_for_token(self, token):
        try:
            return self.live_target(
                token["user_id"], token["target_kind"], token["target_id"]
            )
        except (ValueError, PermissionError, web.HTTPNotFound):
            # Revoke just the rejected token; another session may have replaced it.
            self.store.revoke_agent_token(token["id"])
            raise web.HTTPUnauthorized(headers=CHALLENGE) from None

    def authenticate(self, raw, *, touch=False):
        token = self.store.authenticate_agent_token(raw, touch=touch)
        if not token:
            raise web.HTTPUnauthorized(headers=CHALLENGE)
        return token

    async def handle_mcp_request(self, request):
        scheme, _, raw = request.headers.get("Authorization", "").partition(" ")
        token = self.authenticate(raw if scheme.lower() == "bearer" else None)
        self.usage.check(token["id"])
        target = self.target_for_token(token)
        self.authenticate(raw, touch=True)
        if (
            token["target_kind"] == "quest"
            and self.store.clock() - target["activity"] >= 15
        ):
            self.store.touch_agent_run(target)

        if request.headers.get("MCP-Protocol-Version", DEFAULT_VERSION) not in VERSIONS:
            return rpc(
                None,
                code=-32600,
                message="Unsupported MCP protocol version.",
                status=400,
            )
        try:
            data = await request.json()
        except (ValueError, UnicodeError, RecursionError):
            return rpc(None, code=-32700, message="Parse error.", status=400)
        if (
            not isinstance(data, dict)
            or data.get("jsonrpc") != "2.0"
            or not isinstance(data.get("method"), str)
        ):
            return rpc(None, code=-32600, message="Invalid request.", status=400)
        identifier = data.get("id")
        if "id" in data and type(identifier) not in (str, int):
            return rpc(None, code=-32600, message="Invalid request id.", status=400)
        method, params = data["method"], data.get("params", {})
        if (
            method == "notifications/initialized"
            and "id" not in data
            and isinstance(params, dict)
        ):
            return web.Response(status=202)
        if "id" not in data:
            return rpc(None, code=-32600, message="Invalid notification.", status=400)
        if not isinstance(params, dict):
            return rpc(identifier, code=-32602, message="Invalid params.")
        try:
            if method == "initialize":
                version = params.get("protocolVersion")
                if not isinstance(version, str):
                    raise InvalidParams("A protocol version is required.")
                result = {
                    "protocolVersion": version
                    if version in VERSIONS
                    else DEFAULT_VERSION,
                    "capabilities": {"tools": {}},
                    "serverInfo": {
                        "name": "devops-quests-sandbox",
                        "version": self.version,
                    },
                    "instructions": INSTRUCTIONS,
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": list(TOOLS.values())}
            elif method == "tools/call":
                name = params.get("name")
                if not isinstance(name, str):
                    raise InvalidParams("A tool name is required.")
                if name not in TOOLS:
                    result = self.content("Unknown diagnostic tool.", True)
                else:
                    args = arguments(name, params.get("arguments", {}))
                    result = await self.call(raw, token, name, args)
            else:
                return rpc(identifier, code=-32601, message="Method not found.")
        except InvalidParams as error:
            return rpc(identifier, code=-32602, message=str(error))
        return rpc(identifier, result=result)

    @staticmethod
    def content(text, error=False):
        return {"content": [{"type": "text", "text": bounded(text)}], "isError": error}

    async def call(self, raw, token, name, args):
        key = (token["target_kind"], token["target_id"])
        slot = self.slots.setdefault(key, asyncio.Semaphore(2))
        async with slot:
            self.authenticate(raw)
            target = self.target_for_token(token)
            runtime = (
                self.engine.runtime if key[0] == "quest" else self.labs.factory(target)
            )
            try:
                # A disconnected HTTP caller must not release the slot until the
                # existing non-root diagnostic has returned.
                task = asyncio.create_task(
                    asyncio.to_thread(
                        self.diagnostic, runtime, target, key[0], name, args
                    )
                )
                try:
                    output = await asyncio.shield(task)
                except asyncio.CancelledError:
                    with contextlib.suppress(Exception):
                        await task
                    raise
            except (OSError, RuntimeError, subprocess.SubprocessError):
                output = self.content("Diagnostic unavailable in this sandbox.", True)
            self.authenticate(raw)
            self.target_for_token(token)
            return output

    def diagnostic(self, runtime, target, kind, name, args):
        if name == "get_context":
            return self.content(
                json.dumps(self.context(runtime, target, kind), ensure_ascii=False)
            )
        # Pinned workstation images use ~/quest and ~/lab. The MCP workspace
        # is a virtual root over that existing directory, never the entire home.
        root = "/home/hacker/" + ("quest" if kind == "quest" else "lab")
        payload = {"root": root, "tool": name, "args": dict(args), "commands": []}
        opts = payload["args"]
        if name in {"list_files", "read_file", "inspect_workspace_tools"}:
            field = "subdir" if name == "inspect_workspace_tools" else "path"
            opts[field] = relative(opts.get(field, "."))
        if name == "list_files":
            depth = opts.setdefault("max_depth", 3)
            if not 1 <= depth <= 5:
                raise InvalidParams("Depth must be between 1 and 5.")
        elif name == "read_file":
            start = opts.setdefault("start_line", 1)
            end = opts.setdefault("end_line", start + 199)
            if (
                opts["path"].split("/")[-1] == "."
                or not 1 <= start <= end <= 20000
                or end - start >= 300
            ):
                raise InvalidParams("Invalid file path or line range.")
        elif name == "inspect_workspace_tools":
            payload["commands"] = WORKSPACE_COMMANDS[opts["view"]]
        else:
            payload["commands"] = [
                self.service_command(runtime, target, kind, name, opts)
            ]
        encoded = base64.b64encode(json.dumps(payload).encode()).decode()
        script = (
            "/usr/bin/python3 -I -c " + shlex.quote(SOURCE) + " " + shlex.quote(encoded)
        )
        result = runtime.exec(
            target, script, root=False, check=False, timeout=DEFAULT_TIMEOUT
        )
        if result.returncode:
            return self.content(
                "Diagnostic unavailable or path is outside the permitted workspace.",
                True,
            )
        return self.content(clean(result.stdout))

    def service_command(self, runtime, target, kind, name, opts):
        view = opts["view"]
        tail = str(max(1, min(200, opts.get("tail_lines", 100))))
        if name == "inspect_docker":
            if not runtime.dependencies(target) & {"tofu", "registry"}:
                raise InvalidParams(
                    "This sandbox does not have a nested Docker daemon."
                )
            endpoint = (
                "tcp://docker-" + checked_name(target["id"], r"[a-f0-9]{24}") + ":2376"
            )
            cert = "/run/docker-certs/client/"
            command = [
                "/usr/local/bin/docker",
                "--host",
                endpoint,
                "--tlsverify",
                "--tlscacert",
                cert + "ca.pem",
                "--tlscert",
                cert + "cert.pem",
                "--tlskey",
                cert + "key.pem",
            ]
            if view == "ps":
                return command + [
                    "ps",
                    "-a",
                    "--format",
                    "table {{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}",
                ]
            if view == "images":
                return command + [
                    "images",
                    "--format",
                    "table {{.Repository}}\t{{.Tag}}\t{{.ID}}\t{{.Size}}",
                ]
            container = checked_name(opts.get("container", ""), DOCKER_NAME)
            if view == "logs":
                return command + ["logs", "--tail", tail, container]
            return command + [
                "inspect",
                "--type",
                "container",
                "--format",
                "{{.State.Status}} {{.State.Running}} {{.State.ExitCode}} {{.State.OOMKilled}}",
                container,
            ]
        default = runtime.namespace(target) if kind == "quest" else "default"
        namespace = checked_name(opts.get("namespace", default), LABEL)
        if kind == "quest" and namespace != default:
            raise InvalidParams("Quest diagnostics are limited to its namespace.")
        scope = ["-n", namespace]
        if name == "inspect_helm":
            if view == "list":
                return ["/usr/local/bin/helm", "list", *scope]
            release = checked_name(
                opts.get("release", ""), r"[a-z0-9](?:[-a-z0-9]{0,51}[a-z0-9])?"
            )
            return ["/usr/local/bin/helm", view, release, *scope, "-o", "json"]
        command = ["/usr/local/bin/kubectl", "--request-timeout=12s", *scope]
        if view == "summary":
            return command + [
                "get",
                "pods,svc,deploy,rs,sts,ds,ing,cm,pvc,jobs,cronjobs",
                "-o",
                "wide",
            ]
        if view == "events":
            return command + ["get", "events", "--sort-by=.lastTimestamp"]
        resource = checked_name(opts.get("name", ""), RESOURCE_NAME)
        if view == "logs":
            command += ["logs", resource, "--tail=" + tail]
            if "container" in opts:
                command += ["-c", checked_name(opts["container"], LABEL)]
            return command
        if "resource_type" not in opts:
            raise InvalidParams("A supported resource type is required.")
        return command + [
            "get",
            opts["resource_type"],
            resource,
            "-o",
            "custom-columns=NAME:.metadata.name,KIND:.kind,CREATED:.metadata.creationTimestamp,"
            "PHASE:.status.phase,READY:.status.readyReplicas,REPLICAS:.status.replicas",
        ]

    def context(self, runtime, target, kind):
        if kind == "lab":
            profile = self.labs.catalog.profile(target["profile"])
            # Name only roles known from the selected profile, never host identities.
            roles = sorted(set(profile["services"]) | {"workstation"})
            return {key: target[key] for key in ("id", "profile", "status")} | {
                "title": profile["title"],
                "description": profile["description"],
                "nodes": roles,
                "instructions": INSTRUCTIONS,
            }
        quest = self.catalog.public(target["level"], target["hints"], False, False)
        stage = quest["stages"][target["stage"]]
        return {
            key: quest[key] for key in ("id", "title", "track", "difficulty", "hints")
        } | {
            "stage": target["stage"],
            "stage_total": len(quest["stages"]),
            "brief": stage["brief"],
            "objectives": [
                {"text": title, "passed": bool(passed)}
                for title, passed in zip(
                    stage["objectives"],
                    target["goals"] + [False] * len(stage["objectives"]),
                )
            ],
            # Return only structured feedback, never check stdout or shell history.
            "diagnostics": [
                {key: item[key] for key in ("objective", "reason", "diagnostic_keys")}
                for item in self.engine.keep_failures(target)
            ],
            "events": [
                event["message"]["key"]
                for event in target["events"][-10:]
                if "message" in event
            ],
            "nodes": ["workstation", *sorted(runtime.dependencies(target))],
            "namespace": runtime.namespace(target)
            if "kubernetes" in runtime.dependencies(target)
            else None,
            "instructions": INSTRUCTIONS,
        }
