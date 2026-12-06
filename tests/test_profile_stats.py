"""Personal aggregates are derived from existing rows and scoped to the session."""

import pytest
from aiohttp.test_utils import TestClient, TestServer

from devops_quests.catalog import Catalog
from devops_quests.engine import Engine
from devops_quests.server import COOKIE, make_app
from devops_quests.store import Store


@pytest.fixture
def store(tmp_path):
    store = Store(tmp_path / "progress.db", clock=lambda: 100)
    store.bootstrap()
    return store


def record_run(store, user, level, *, hints=0, resets=0, passed=False, mode="free"):
    run = store.create_run(user, level, mode)
    store.update(run, hints=hints, resets=resets)
    run = store.run(run["id"], user)
    if passed:
        store.finish(run)
    else:
        store.update(run, status="abandoned")


def test_empty_user(store):
    assert store.user_stats(1) == {
        "summary": dict(
            passed=0,
            no_hint_passes=0,
            total_score=0,
            attempts=0,
            exam_attempts=0,
            exam_passed=0,
            median_seconds=None,
            check_runs=0,
            check_failures=0,
        ),
        "review": [],
    }


def test_historical_progress_and_reset_counters(store):
    record_run(store, 1, 1, passed=True)
    record_run(store, 1, 2, hints=2)
    record_run(store, 1, 2, hints=2, resets=1)
    record_run(store, 1, 2, hints=2, resets=2)
    record_run(store, 1, 3, hints=1, passed=True)
    record_run(store, 1, 4, mode="exam", passed=True)
    record_run(store, 1, 4, mode="exam")
    with store.connect() as db:
        db.execute("DROP TABLE quest_events")
    result = Store(store.path).user_stats(1)
    assert result["summary"] == {
        "passed": 2,
        "no_hint_passes": 1,
        "total_score": sum(row["score"] for row in store.progress(1)),
        "attempts": 7,
        "exam_attempts": 2,
        "exam_passed": 1,
        "median_seconds": 0,
        "check_runs": 0,
        "check_failures": 0,
    }
    assert [row["level"] for row in result["review"]] == [2, 4, 3]
    assert result["review"][0] == {
        "level": 2,
        "status": "attempted",
        "attempts": 3,
        "hints": 2,
        "resets": 2,
        "check_runs": 0,
        "check_failures": 0,
        "best_seconds": None,
    }


def test_missing_pass_duration_is_excluded_from_median(store):
    record_run(store, 1, 1, hints=1, passed=True)
    with store.connect() as db:
        db.execute("UPDATE progress SET seconds=NULL WHERE user_id=1 AND level=1")

    result = store.user_stats(1)
    assert result["summary"]["passed"] == 1
    assert result["summary"]["median_seconds"] is None
    assert result["review"][0]["best_seconds"] is None

    record_run(store, 1, 2, passed=True)
    result = store.user_stats(1)
    assert result["summary"]["passed"] == 2
    assert result["summary"]["median_seconds"] == 0


def test_review_prioritizes_unfinished_then_friction_and_caps_at_eight(store):
    record_run(store, 1, 1, hints=3, passed=True)
    for level in range(2, 12):
        record_run(store, 1, level)
    store.record_quest_event(1, 10, "check_fail")
    store.record_quest_event(1, 10, "check_pass")
    store.record_quest_event(1, 10, "hint", step=1)
    result = store.user_stats(1)
    assert [row["level"] for row in result["review"]] == [10, 2, 3, 4, 5, 6, 7, 8]
    assert result["review"][0]["check_runs"] == result["summary"]["check_runs"] == 2
    assert (
        result["review"][0]["check_failures"]
        == result["summary"]["check_failures"]
        == 1
    )


async def test_profile_stats_api_isolates_users_and_preserves_admin_boundary(store):
    admin = store.login(
        "admin", (store.path.parent / "admin-password").read_text().strip(), "test"
    )
    password = "synthetic player password"
    store.add_user("player", password, store.session(admin))
    player = store.login("player", password, "test")
    user_id = store.session(player)["user_id"]
    record_run(store, user_id, 2, hints=1, passed=True)
    record_run(store, 1, 99, hints=3, passed=True)
    store.record_quest_event(user_id, 2, "check_pass")
    store.record_quest_event(1, 99, "check_fail")
    catalog = Catalog()
    async with TestClient(
        TestServer(make_app(store, catalog, Engine(store, catalog, None), base="/demo"))
    ) as client:
        path = "/demo/api/profile/stats"
        assert (await client.get(path)).status == 401
        headers = {"Cookie": f"{COOKIE}={player}"}
        response = await client.get(path + "?user_id=1", headers=headers)
        assert response.status == 200
        data = await response.json()
        assert data == store.user_stats(user_id)
        assert (
            data["summary"]["passed"]
            == data["summary"]["attempts"]
            == data["summary"]["check_runs"]
            == 1
        )
        assert data["summary"]["check_failures"] == 0
        assert [row["level"] for row in data["review"]] == [2]
        global_path = "/demo/api/admin/metrics"
        assert (await client.get(global_path, headers=headers)).status == 403
        admin_headers = {"Cookie": f"{COOKIE}={admin}"}
        global_response = await client.get(global_path, headers=admin_headers)
        assert global_response.status == 200
        assert {row["level"] for row in (await global_response.json())["quests"]} == {
            2,
            99,
        }
        admin_response = await client.get(path, headers=admin_headers)
        assert [row["level"] for row in (await admin_response.json())["review"]] == [99]
