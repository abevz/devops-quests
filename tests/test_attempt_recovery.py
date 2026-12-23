"""Failure and concurrency contracts for real quest transitions with a stub runtime."""

import asyncio
import json
import sqlite3
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from aiohttp.test_utils import TestServer

from devops_quests.catalog import Catalog
from devops_quests.engine import Engine
from devops_quests.runtime import Runtime
from devops_quests.scoring import breakdown
from devops_quests.server import make_app
from devops_quests.store import Store


@pytest.fixture(scope="module")
def catalog():
    return Catalog()


@pytest.fixture
def engine(tmp_path, catalog):
    store = Store(tmp_path / "progress.db", clock=lambda: 100)
    store.bootstrap()
    runtime = Mock()
    runtime.exec.return_value = SimpleNamespace(returncode=0, stdout="", stderr="")
    return Engine(store, catalog, runtime)


@pytest.mark.parametrize("failure", ["create", "exec", "restart"])
async def test_briefing_hint_waits_for_playable_attempt(engine, failure):
    store = engine.store
    store.reveal_briefing_hint(1, 1, 3, confirmed=True)
    if failure == "restart":
        store.create_run(1, 1, "normal")
        engine = Engine(Store(store.path, store.clock), engine.catalog, engine.runtime)
        engine.recover()
    else:
        operation = getattr(engine.runtime, failure)
        operation.side_effect = RuntimeError("initial setup")
        with pytest.raises(RuntimeError, match="initial setup"):
            await engine.start(1, 1)
        operation.side_effect = None
    assert not store.active()
    assert store.history(1)[0]["hints"] == 0
    assert store.briefing_hint_count(1, 1) == 1
    run = await engine.start(1, 1)
    assert run["hints"] == 1
    assert store.briefing_hint_count(1, 1) == 0
    assert (await engine.poll(run, final=True))["score"] == breakdown(0, 1, 0)["score"]
    assert "No hints" not in json.loads(store.progress(1)[0]["achievements"])
    assert (await engine.start(1, 1))["hints"] == 0


async def test_reset_rejects_concurrent_and_stale_hints(engine):
    store = engine.store
    run = await engine.start(1, 1)
    engine.hint(run)
    entered, release = threading.Event(), threading.Event()

    def teardown(_):
        entered.set()
        assert release.wait(5)

    engine.runtime.teardown.side_effect = teardown
    resetting = asyncio.create_task(engine.reset(run))
    try:
        assert await asyncio.to_thread(entered.wait, 5)
        with pytest.raises(ValueError, match="preparing"):
            engine.hint(run)
    finally:
        release.set()
        fresh = await resetting
    with pytest.raises(ValueError, match="no_active"):
        engine.hint(run)
    assert (fresh["hints"], fresh["resets"]) == (1, 1)
    assert (await engine.poll(fresh, final=True))["score"] == breakdown(0, 1, 1)[
        "score"
    ]
    assert "No hints" not in json.loads(store.progress(1)[0]["achievements"])
    with store.connect() as db:
        assert (
            db.execute(
                "SELECT COUNT(*) FROM quest_events WHERE kind='hint'"
            ).fetchone()[0]
            == 1
        )


async def test_failed_reset_keeps_accepted_hint_for_retry(engine):
    run = engine.hint(await engine.start(1, 1))
    engine.runtime.create.side_effect = RuntimeError("replacement")
    with pytest.raises(RuntimeError, match="replacement"):
        await engine.reset(run)
    engine.runtime.create.side_effect = None
    assert (await engine.start(1, 1))["hints"] == 1


@pytest.mark.parametrize("final", [False, True])
@pytest.mark.parametrize("level,failure", [(10, "exec"), (51, "capture_facts")])
async def test_next_stage_failure_never_exposes_or_replays_setup(
    engine, final, level, failure
):
    run = await engine.start(1, level, "free")
    operation = getattr(engine.runtime, failure)
    successful = operation.return_value

    def fail_setup(candidate, *args, **kwargs):
        if candidate["stage"] == 1:
            assert candidate["id"] in engine.preparing
            assert engine.store.run(candidate["id"], 1)["stage"] == 0
            raise RuntimeError("stage preparation")
        return successful

    operation.side_effect = fail_setup
    with pytest.raises(RuntimeError, match="stage preparation"):
        await engine.poll(run, final=final)
    calls = engine.runtime.mock_calls.copy()
    result = await engine.poll(run, final=True)
    assert (result["status"], result["stage"]) == ("setup_failed", 0)
    assert engine.runtime.mock_calls == calls
    assert not engine.preparing and not engine.store.active()
    assert not engine.store.progress(1)
    engine.runtime.teardown.assert_called_once()


@pytest.mark.parametrize("status", ["passed", "expired", "idle", "setup_failed"])
async def test_failed_cleanup_reserves_bay_until_confirmed_recovery(engine, status):
    store, runtime = engine.store, engine.runtime
    runtime.teardown.side_effect = RuntimeError("cleanup failed")
    if status == "setup_failed":
        runtime.create.side_effect = RuntimeError("create failed")
        with pytest.raises(RuntimeError):
            await engine.start(1, 1)
        run = store.run(user=1)
    else:
        if status == "expired":
            store.finish(store.create_run(1, 1, "normal"))
            run = await engine.start(1, 1, "exam", 1)
            store.clock = lambda: 161
        else:
            run = await engine.start(1, 1)
        if status == "idle":
            store.clock = lambda: 1900
        with pytest.raises(RuntimeError, match="cleanup failed"):
            await engine.poll(run, final=True)
    result = store.run(run["id"], 1)
    assert result["status"] == status and not store.active()
    if status == "passed":
        assert store.progress(1)[0]["score"] == result["score"] > 0
    progress = store.progress(1)
    restarted = Engine(Store(store.path), engine.catalog, runtime)
    restarted.recover()
    with pytest.raises(ValueError, match="busy"):
        await restarted.start(1, 1)
    with pytest.raises(ValueError, match="lab_busy"):
        store.reserve_lab(store.save_lab(1, "helm", "1:synthetic"))
    runtime.teardown.side_effect = None
    runtime.create.side_effect = None
    restarted.recover()
    restarted.recover()
    assert [call.args[0]["id"] for call in runtime.teardown.call_args_list] == [
        run["id"]
    ] * 3
    assert store.run(run["id"], 1) == result and store.progress(1) == progress
    assert (await restarted.start(1, 1))["status"] == "active"


async def test_recovery_refuses_foreign_container(engine, tmp_path, monkeypatch):
    run = await engine.start(1, 1)
    runtime = Runtime(tmp_path / "runtime")
    foreign = {"Config": {"Labels": {"devops-quests.installation": "foreign"}}}
    monkeypatch.setattr(runtime, "inspect", lambda name: foreign)
    monkeypatch.setattr(runtime, "docker", Mock())
    engine.runtime = runtime
    engine.recover()
    runtime.docker.assert_not_called()
    assert [row["id"] for row in engine.store.pending_cleanup()] == [run["id"]]


async def test_successful_setup_publishes_next_stage_and_resets_goals(engine):
    run = await engine.start(1, 10, "free")
    advanced = await engine.poll(run, final=True)
    assert advanced["stage"] == 1 and advanced["goals"] == []
    assert advanced["check_result"]["status"] == "advanced"
    assert advanced["id"] not in engine.preparing
    assert (await engine.poll(advanced, final=True))["status"] == "passed"


@pytest.mark.parametrize("persistent", [False, True])
async def test_background_read_errors_retry_with_delay_and_cancel(
    engine, monkeypatch, persistent, caplog
):
    error = sqlite3.OperationalError("read failed")
    engine.store.active = Mock(side_effect=error if persistent else [error, []])
    delays = []

    async def sleep(delay):
        delays.append(delay)
        if len(delays) == 2:
            raise asyncio.CancelledError

    monkeypatch.setattr("devops_quests.engine.asyncio.sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        await engine.background()
    assert engine.store.active.call_count == 2
    assert all(0 < delay <= 10 for delay in delays)
    assert "read failed" in caplog.text


@pytest.mark.parametrize("failure", ["read", "teardown", "task", "cancel"])
async def test_shutdown_isolates_failures_and_always_stops_labs(
    engine, failure, caplog
):
    store = engine.store
    run = store.create_run(1, 1, "normal")
    store.add_user("student", "a long fixture password", {"user_id": 1, "admin": True})
    other = store.create_run(2, 1, "normal")
    labs = SimpleNamespace(recover=AsyncMock(), shutdown=AsyncMock())
    if failure == "read":
        store.active = Mock(side_effect=sqlite3.OperationalError("unavailable"))
    elif failure == "teardown":
        engine.runtime.teardown.side_effect = [RuntimeError("busy"), None]
    failed = asyncio.Event()

    async def background():
        failed.set()
        if failure == "task":
            raise RuntimeError("loop stopped")
        if failure == "cancel":
            raise asyncio.CancelledError
        await asyncio.Event().wait()

    engine.background = background
    server = TestServer(make_app(store, engine.catalog, engine, labs=labs))
    await server.start_server()
    try:
        await asyncio.wait_for(failed.wait(), 2)
        await asyncio.sleep(0)
    finally:
        await server.close()
    labs.shutdown.assert_awaited_once()
    if failure == "task":
        assert "loop stopped" in caplog.text
    if failure != "read":
        assert {
            call.args[0]["id"] for call in engine.runtime.teardown.call_args_list
        } == {run["id"], other["id"]}
        assert store.run(other["id"], 2)["status"] == "interrupted"
