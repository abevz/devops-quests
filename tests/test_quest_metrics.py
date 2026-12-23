"""Local quest metrics use structured events and preserve saved state."""

import hashlib
import json
from subprocess import CompletedProcess
from types import SimpleNamespace

import pytest
from aiohttp.test_utils import TestClient, TestServer

from devops_quests.catalog import Catalog
from devops_quests.engine import Engine
from devops_quests.server import COOKIE, make_app
from devops_quests.store import Store


def snapshot(store):
    tables = (
        "users",
        "preferences",
        "runs",
        "progress",
        "completion_routes",
        "briefing_hints",
        "run_score_details",
        "labs",
    )
    with store.connect() as db:
        data = {
            table: [
                tuple(row)
                for row in db.execute(f"SELECT * FROM {table} ORDER BY rowid")
            ]
            for table in tables
        }
    assert all(data.values())
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


@pytest.mark.parametrize("table", ["quest_events", "pending_cleanup"])
def test_additive_migration_and_rollback_preserve_state(tmp_path, table):
    store = Store(tmp_path / "progress.db", clock=lambda: 100)
    store.bootstrap()
    store.set_preferences(1, "de", "ru")
    store.reveal_briefing_hint(1, 2, 3, confirmed=True)
    store.finish(store.create_run(1, 1, "normal"))
    store.save_lab(1, "helm", "1:synthetic")
    with store.connect() as db:
        db.execute(f"DROP TABLE {table}")
    initial = snapshot(store)

    migrated = Store(store.path)
    if table == "quest_events":
        migrated.record_quest_event(1, 2, "hint", step=3)
        assert migrated.quest_metrics()["totals"]["hint_3"] == 1
    else:
        assert migrated.pending_cleanup() == []
    forward = snapshot(migrated)

    with migrated.connect() as db:
        db.execute(f"DROP TABLE {table}")
        assert not db.execute(
            "SELECT 1 FROM sqlite_master WHERE tbl_name=?", (table,)
        ).fetchone()
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
    rolled_back = snapshot(migrated)
    print(
        f"Before: {initial}\nAfter migration: {forward}\nAfter rollback: {rolled_back}"
    )
    assert initial == forward == rolled_back


def events(store):
    with store.connect() as db:
        return [
            tuple(row)
            for row in db.execute(
                "SELECT kind,run_id,step,condition,seconds FROM quest_events ORDER BY id"
            )
        ]


async def test_only_new_hints_and_explicit_checks_are_recorded(tmp_path):
    clock = [100]
    store = Store(tmp_path / "progress.db", clock=lambda: clock[0])
    store.bootstrap()
    catalog = Catalog()
    diagnosed = next(
        key.removeprefix("diagnostics.")
        for key in catalog.messages[1]["en"]
        if key.startswith("diagnostics.")
    )
    responses = []
    runtime = SimpleNamespace(
        exec=lambda *_args, **_kwargs: responses.pop(0), teardown=lambda _run: None
    )
    engine = Engine(store, catalog, runtime)
    with pytest.raises(PermissionError):
        store.reveal_briefing_hint(1, 1, 3)
    assert events(store) == []
    for _ in range(4):
        store.reveal_briefing_hint(1, 1, 3, confirmed=True)
    run = store.create_run(1, 1, "free")
    store.ready(run)
    run = store.run(run["id"], 1)
    assert run["hints"] == 3
    engine.hint(run)
    assert events(store) == [("hint", None, step, None, None) for step in (1, 2, 3)]
    store.update(run, hints=0)
    for _ in range(4):
        engine.hint(run)
    expected = [("hint", None, step, None, None) for step in (1, 2, 3)] + [
        ("hint", run["id"], step, None, None) for step in (1, 2, 3)
    ]

    failures = [
        CompletedProcess(
            [],
            1,
            f"secret=synthetic-secret [DQ:{diagnosed}] [DQ:unregistered_secret]",
            "",
        ),
        CompletedProcess([], 1, "", "missing file: no such file"),
    ]
    responses.extend(failures)
    await engine.poll(run)
    assert events(store) == expected
    responses.extend(failures)
    await engine.poll(run, final=True)
    expected += [
        ("check_fail", run["id"], None, None, None),
        ("condition_fail", run["id"], None, diagnosed, None),
        ("condition_fail", run["id"], None, "objective_1:checks.cause.missing", None),
    ]
    assert events(store) == expected
    clock[0] += 74
    responses.extend([CompletedProcess([], 0, "", "")] * 2)
    assert (await engine.poll(run, final=True))["status"] == "passed"
    expected += [
        ("check_pass", run["id"], None, None, None),
        ("pass", run["id"], None, None, 74),
    ]
    store.finish(run)
    assert events(store) == expected


async def test_metrics_api_requires_admin_and_returns_only_ranked_aggregates(tmp_path):
    store = Store(tmp_path / "progress.db")
    admin = store.login("admin", store.bootstrap().read_text().strip(), "test")
    store.add_user("player", "synthetic player password", store.session(admin))
    player = store.login("player", "synthetic player password", "test")
    for step in (1, 2, 3):
        store.record_quest_event(1, 38, "hint", step=step)
    store.record_quest_event(1, 38, "check_fail")
    for condition in ("z", "a", "b", "b", "c"):
        store.record_quest_event(1, 38, "condition_fail", condition=condition)
    store.record_quest_event(1, 38, "check_pass")
    for seconds in (65, 75):
        store.record_quest_event(1, 38, "pass", seconds=seconds)
    for level in (4, 2):
        store.record_quest_event(1, level, "check_fail")

    catalog = Catalog()
    engine = Engine(store, catalog, None)
    async with TestClient(
        TestServer(make_app(store, catalog, engine, base="/demo"))
    ) as client:
        path = "/demo/api/admin/metrics"
        assert (await client.get(path)).status == 401
        assert (
            await client.get(path, headers={"Cookie": f"{COOKIE}={player}"})
        ).status == 403
        response = await client.get(path, headers={"Cookie": f"{COOKIE}={admin}"})
        assert response.status == 200
        metrics = await response.json()
        assert metrics["totals"] == {
            "quests": 3,
            "hints": 3,
            "hint_3": 1,
            "check_runs": 4,
            "check_failures": 3,
            "passes": 2,
        }
        assert [row["level"] for row in metrics["quests"]] == [38, 2, 4]
        assert metrics["quests"][0] == {
            "level": 38,
            "hints": 3,
            "hint_steps": {"1": 1, "2": 1, "3": 1},
            "hint_3": 1,
            "check_runs": 2,
            "check_failures": 1,
            "passes": 2,
            "median_seconds": 70,
            "top_conditions": [
                {"condition": "b", "count": 2},
                {"condition": "a", "count": 1},
                {"condition": "c", "count": 1},
            ],
            "problem_score": 8,
        }
        assert metrics["quests"][1]["median_seconds"] is None
