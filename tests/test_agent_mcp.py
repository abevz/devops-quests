import asyncio
import base64
import hashlib
import json
import shlex
import subprocess
import sys
from types import SimpleNamespace

import pytest
from aiohttp.test_utils import TestClient, TestServer

from devops_quests.agent_diagnostics import execute
from devops_quests.agent_mcp import AgentMCP, InvalidParams, MAX_OUTPUT_BYTES, TOOLS
from devops_quests.catalog import Catalog
from devops_quests.engine import Engine
from devops_quests.labs import LabCatalog, LabManager
from devops_quests.server import COOKIE, make_app
from devops_quests.store import Store

PASSWORD = "fixture learner password"


@pytest.fixture
def store(tmp_path):
    now = [1000]
    store = Store(tmp_path / "progress.db", clock=lambda: now[0])
    store.initialize_admin("admin", PASSWORD)
    store.now = now
    return store


@pytest.fixture(scope="module")
def catalog():
    return Catalog()


class Sandbox:
    def __init__(self, path):
        self.path = path
        self.commands = []

    def exec(self, target, script, **options):
        assert options == {"root": False, "check": False, "timeout": 20}
        binary, isolated, command, source, encoded = shlex.split(script)
        assert [binary, isolated, command] == ["/usr/bin/python3", "-I", "-c"]
        payload = json.loads(base64.b64decode(encoded))
        self.commands.append((target["id"], payload))
        if payload["commands"]:
            return SimpleNamespace(returncode=0, stdout="sample output\n")
        payload["root"] = str(self.path)
        fixture = base64.b64encode(json.dumps(payload).encode()).decode()
        return subprocess.run(
            [sys.executable, "-I", "-c", source, fixture],
            capture_output=True,
            text=True,
            timeout=5,
        )

    def dependencies(self, target):
        return {"kubernetes", "tofu"}

    def namespace(self, target):
        return "dq-" + target["id"]

    def teardown(self, target):
        pass

    start = stop = delete = teardown


def create(store, target, kind="quest"):
    return store.create_agent_token(target["user_id"], kind, target["id"])


def test_token_hash_replacement_ttl_and_finish(store):
    run = store.create_run(1, 1, "normal")
    old = create(store, run)
    new = create(store, run)
    assert store.authenticate_agent_token(old["token"]) is None
    assert "token" not in store.active_agent_token(1, "quest", run["id"])
    with store.connect() as db:
        row = db.execute(
            "SELECT token_hash FROM agent_tokens WHERE id=?", (new["id"],)
        ).fetchone()
        assert row[0] == hashlib.sha256(new["token"].encode()).hexdigest()
    assert new["token"].encode() not in store.path.read_bytes()
    assert store.authenticate_agent_token(new["token"])["last_used"] == 1000
    store.now[0] = 1009
    assert store.authenticate_agent_token(new["token"])["last_used"] == 1000
    store.now[0] = 1010
    assert store.authenticate_agent_token(new["token"])["last_used"] == 1010
    store.now[0] = new["expires"]
    assert store.authenticate_agent_token(new["token"]) is None
    store.now[0] = 1011
    alive = create(store, run)
    store.finish(run)
    assert store.authenticate_agent_token(alive["token"]) is None


@pytest.mark.parametrize(
    "event", ["logout", "disable", "change_password", "reset_password"]
)
def test_account_security_revokes_tokens(store, event):
    owner = store.login("admin", PASSWORD, "test")
    actor = store.session(owner)
    store.add_user("student", PASSWORD, actor)
    session = store.login("student", PASSWORD, "test")
    student = store.session(session)
    user = student["user_id"]
    token = create(store, store.create_run(user, 1, "normal"))
    if event == "logout":
        store.logout(session)
    elif event == "disable":
        store.set_enabled(actor, user, False)
    elif event == "change_password":
        store.change_password(
            student, session, PASSWORD, PASSWORD + " new", PASSWORD + " new"
        )
    else:
        store.reset_password(actor, user, PASSWORD + " new")
    assert store.authenticate_agent_token(token["token"]) is None
    with store.connect() as db:
        assert db.execute("SELECT revoked FROM agent_tokens").fetchone()[0] is not None


@pytest.mark.parametrize("action", ["stop", "reset", "idle"])
async def test_quest_lifecycle(store, catalog, tmp_path, action):
    run = store.create_run(1, 1, "normal")
    token = create(store, run)
    engine = Engine(store, catalog, Sandbox(tmp_path))
    if action == "stop":
        await engine.stop(1)
    elif action == "reset":

        async def restart(*args):
            return store.create_run(1, 1, "normal")

        engine._start = restart
        await engine.reset(run)
    else:
        store.now[0] += 1800
        await engine.poll(run)
    assert store.authenticate_agent_token(token["token"]) is None


@pytest.mark.parametrize("action", ["stop", "reset", "delete", "recover"])
async def test_lab_lifecycle(store, catalog, tmp_path, action):
    engine = Engine(store, catalog, Sandbox(tmp_path))
    profiles = LabCatalog(catalog.root)
    lab = store.save_lab(1, "ansible", profiles.profile("ansible")["version"])
    store.update_lab(lab, status="running", slot=1)
    token = create(store, lab, "lab")
    assert token["expires"] - token["created"] == 14400
    manager = LabManager(store, engine, profiles, lambda lab: engine.runtime)
    if action == "recover":
        await manager.recover()
    else:
        await manager.action(1, lab["id"], action, lab["id"])
        await asyncio.gather(*manager.tasks.values())
    assert store.authenticate_agent_token(token["token"]) is None


def test_diagnostics_follow_fixed_scope_and_protect_workspace(store, catalog, tmp_path):
    tmp_path = tmp_path / "workspace"
    tmp_path.mkdir()
    sandbox = Sandbox(tmp_path)
    run = store.create_run(1, 1, "normal")
    service = AgentMCP(store, catalog, Engine(store, catalog, sandbox), None, "test")

    def call(name, args):
        return service.diagnostic(sandbox, run, "quest", name, args)

    (tmp_path / "notes.txt").write_text("first\npassword=banned-value\nlast\n")
    (tmp_path / "escape").symlink_to("/etc")
    (tmp_path / "alias.txt").symlink_to("/etc/passwd")
    (tmp_path / "env.key").write_text("sensitive")
    from os import mkfifo

    mkfifo(tmp_path / "fifo")
    text = call("list_files", {})["content"][0]["text"]
    assert text == "notes.txt"
    assert call("read_file", {"path": "notes.txt"})["content"][0]["text"] == (
        "1: first\n[sensitive line omitted]\n3: last"
    )
    for path in ("escape/hosts", "alias.txt", "fifo"):
        assert call("read_file", {"path": path})["isError"]
    for path in (
        "/etc/passwd",
        "/run/dq/kubeconfig",
        "../x",
        "x/../y",
        "x\0",
        "env.key",
    ):
        with pytest.raises(InvalidParams):
            call("read_file", {"path": path})
    with pytest.raises(InvalidParams):
        call("inspect_kubernetes", {"view": "summary", "namespace": "other"})
    with pytest.raises(InvalidParams):
        call("inspect_kubernetes", {"view": "logs", "name": "--kubeconfig"})
    call("inspect_kubernetes", {"view": "summary"})
    argv = sandbox.commands[-1][1]["commands"][0]
    assert argv[argv.index("-n") + 1] == sandbox.namespace(run)
    assert "-A" not in argv and "secret" not in " ".join(argv)
    call("inspect_docker", {"view": "state", "container": "sample"})
    argv = sandbox.commands[-1][1]["commands"][0]
    assert argv[argv.index("--host") + 1] == f"tcp://docker-{run['id']}:2376"
    assert ".Config" not in " ".join(argv)
    call("inspect_workspace_tools", {"view": "processes"})
    assert sandbox.commands[-1][1]["commands"][0][-1] == "pid,ppid,user,stat,comm"
    (tmp_path / "big.txt").write_text("a" * 40000)
    out = call("read_file", {"path": "big.txt"})["content"][0]["text"]
    assert len(out.encode()) <= MAX_OUTPUT_BYTES and "[truncated]" in out


async def test_mcp_http_auth_protocol_and_ownership(store, catalog, tmp_path):
    runtime = Sandbox(tmp_path)
    engine = Engine(store, catalog, runtime)
    admin = store.login("admin", PASSWORD, "test")
    owner = store.session(admin)
    store.add_user("other", PASSWORD, owner)
    other = store.session(store.login("other", PASSWORD, "test"))
    run = store.create_run(owner["user_id"], 1, "normal")
    store.update(run, hints=1)
    foreign = store.create_run(other["user_id"], 1, "normal")
    lab = store.save_lab(other["user_id"], "ansible", "version")
    async with TestClient(
        TestServer(make_app(store, catalog, engine, base="/demo"))
    ) as client:
        endpoint = "/demo/api/mcp"
        manage = "/demo/api/agent/token"
        cookie = {"Cookie": f"{COOKIE}={admin}"}
        headers = cookie | {
            "Origin": str(client.make_url("")).rstrip("/"),
            "X-CSRF-Token": owner["csrf"],
        }
        assert (await client.post(endpoint, headers=cookie, json={})).status == 401
        response = await client.get(endpoint)
        assert response.status == 405 and response.headers["Allow"] == "POST"
        assert (
            await client.post(
                endpoint, headers={"Origin": "https://example.test"}, json={}
            )
        ).status == 403
        for kind, target in (("quest", foreign), ("lab", lab)):
            body = {"target_kind": kind, "target_id": target["id"]}
            assert (await client.get(manage, headers=cookie, params=body)).status == 404
            assert (await client.post(manage, headers=headers, json=body)).status == 404
            assert (
                await client.post(manage + "/revoke", headers=headers, json=body)
            ).status == 404
        with store.connect() as db:
            db.execute("UPDATE runs SET mode='exam' WHERE id=?", (run["id"],))
        body = {"target_kind": "quest", "target_id": run["id"]}
        exam_response = await client.post(manage, headers=headers, json=body)
        assert (
            exam_response.status == 403
            and (await exam_response.json())["error"]["key"] == "error.exam_agent"
        )
        with store.connect() as db:
            db.execute("UPDATE runs SET mode='normal' WHERE id=?", (run["id"],))
        assert (
            await client.post(manage, headers=headers, json=body | {"mode": "shell"})
        ).status == 400
        assert (await client.post(manage, headers=cookie, json=body)).status == 403
        issued = await (await client.post(manage, headers=headers, json=body)).json()
        assert issued["mcp_url"] == str(client.make_url(endpoint))
        status = await (await client.get(manage, headers=cookie, params=body)).json()
        assert status["active"] and status["token"] == issued["meta"]
        bearer = {"Authorization": "Bearer " + issued["token"]}

        async def rpc(method, params=None, *, notification=False):
            data = {"jsonrpc": "2.0", "method": method}
            if not notification:
                data["id"] = 1
            if params is not None:
                data["params"] = params
            return await client.post(endpoint, headers=bearer, json=data)

        assert (
            await client.post(endpoint, headers=bearer | cookie, json={})
        ).status == 401
        assert (await rpc("notifications/initialized", notification=True)).status == 202
        init = await (await rpc("initialize", {"protocolVersion": "2025-06-18"})).json()
        assert init["result"]["protocolVersion"] == "2025-06-18"
        assert (await (await rpc("ping")).json())["result"] == {}
        tools = await (await rpc("tools/list")).json()
        assert {tool["name"] for tool in tools["result"]["tools"]} == set(
            TOOLS
        ) and len(TOOLS) == 7
        context = await (await rpc("tools/call", {"name": "get_context"})).json()
        context = json.loads(context["result"]["content"][0]["text"])
        public = catalog.public(1, 3, False, False)
        assert context["hints"] == public["hints"][:1]
        assert not {"solution", "setup", "debrief", "commands"} & context.keys()
        assert (await (await rpc("unknown")).json())["error"]["code"] == -32601
        blocked = await (await rpc("tools/call", {"name": "exec_command"})).json()
        assert blocked["result"]["isError"]
        for name, args in (
            (
                "inspect_kubernetes",
                {"view": "describe", "resource_type": "secrets", "name": "one"},
            ),
            ("inspect_docker", {"view": "run"}),
            ("inspect_helm", {"view": "status", "release": "-A"}),
            ("inspect_workspace_tools", {"view": "git_status", "subdir": ".."}),
        ):
            denied = await (
                await rpc("tools/call", {"name": name, "arguments": args})
            ).json()
            assert denied["error"]["code"] == -32602
        with store.connect() as db:
            db.execute("UPDATE runs SET mode='exam' WHERE id=?", (run["id"],))
        response = await rpc("ping")
        assert response.status == 401 and response.headers[
            "WWW-Authenticate"
        ].startswith("Bearer ")
        assert store.authenticate_agent_token(issued["token"]) is None


def test_static_inventory_and_local_state_never_emit_variables(tmp_path):
    (tmp_path / "inventory.ini").write_text(
        "[web]\napp ansible_ssh_pass=keep-private\n"
    )
    (tmp_path / "terraform.tfstate").write_text(
        json.dumps(
            {
                "resources": [
                    {"type": "sample", "name": "one", "password": "keep-private"}
                ]
            }
        )
    )
    for view, expected in (
        ("ansible_inventory", '{"web": ["app"]}'),
        ("tofu_state", "sample.one"),
    ):
        result = execute(
            {
                "root": str(tmp_path),
                "tool": "inspect_workspace_tools",
                "args": {"view": view},
            }
        )
        assert result == expected


def test_rate_limit_has_rolling_window(monkeypatch):
    from aiohttp import web
    from devops_quests import agent_mcp

    now = [0]
    monkeypatch.setattr(agent_mcp.time, "monotonic", lambda: now[0])
    limit = agent_mcp.RateLimit(60)
    for _ in range(60):
        limit.check("one-token")
    with pytest.raises(web.HTTPTooManyRequests):
        limit.check("one-token")
    limit.check("another-token")
    now[0] = 60
    limit.check("one-token")


async def test_inflight_diagnostics_discard_output_after_revocation(
    store, catalog, tmp_path
):
    import threading
    from aiohttp import web

    run = store.create_run(1, 1, "normal")
    token = create(store, run)
    raw = token["token"]
    service = AgentMCP(
        store, catalog, Engine(store, catalog, Sandbox(tmp_path)), None, "test"
    )
    started = asyncio.Queue()
    loop = asyncio.get_running_loop()
    release = threading.Event()

    def diagnostic(*args):
        loop.call_soon_threadsafe(started.put_nowait, True)
        assert release.wait(5)
        return service.content("queued data")

    service.diagnostic = diagnostic
    tasks = [
        asyncio.create_task(
            service.call(raw, token | {"user_id": 1}, "get_context", {})
        )
        for _ in range(3)
    ]
    try:
        for _ in range(2):
            await asyncio.wait_for(started.get(), 2)
        assert started.empty()
        store.revoke_agent_tokens(1, "quest", run["id"])
    finally:
        release.set()
        results = await asyncio.gather(*tasks, return_exceptions=True)
    assert all(isinstance(result, web.HTTPUnauthorized) for result in results)
    assert started.empty()
