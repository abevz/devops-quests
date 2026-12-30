"""Public incident cards are read-only views of real quest IDs."""

import asyncio
import json
import shutil
from types import SimpleNamespace

import pytest
import yaml
from aiohttp.test_utils import TestClient, TestServer

from devops_quests.catalog import (
    INCIDENT_KEYS,
    INCIDENT_QUESTIONS,
    ROOT,
    Catalog,
    validate_incident,
)
from devops_quests.engine import Engine
from devops_quests.server import COOKIE, make_app
from devops_quests.store import Store
from scripts.validate_i18n import quest_keys

REPORT = {
    "company": "Example Transit",
    "date": "2024-02-29",
    "source": "https://example.org/report",
}


def fixture_catalog(root, *, incident=True):
    """Two existing levels and a synthetic scenario, outside the shipped catalog."""
    shutil.copytree(ROOT / "locales", root / "locales")
    (root / "web").symlink_to(ROOT / "web", target_is_directory=True)
    (root / "images").mkdir()
    shutil.copyfile(ROOT / "images/aliases.json", root / "images/aliases.json")
    (root / "docs").mkdir()
    (root / "docs/guides").symlink_to(ROOT / "docs/guides", target_is_directory=True)
    guides = json.loads((ROOT / "docs/guide-excerpts.json").read_text())
    used = set()
    levels = yaml.safe_load((ROOT / "levels.yaml").read_text())[:2]
    for level in levels:
        folder = f"quests/{level['id']:03}"
        shutil.copytree(ROOT / folder, root / folder)
        hints = yaml.safe_load((root / folder / "quest.yaml").read_text())["hints"]
        used.update(hint["guide"] for hint in hints if "guide" in hint)
    (root / "docs/guide-excerpts.json").write_text(
        json.dumps({key: guides[key] for key in used})
    )
    if incident:
        levels.append(dict(levels[0], id=131, skill="test.skill", story="test.story"))
        folder = root / "quests/131"
        (folder / "i18n").mkdir(parents=True)
        quest = {
            "id": 131,
            "track": "Kubernetes",
            "difficulty": "basics",
            "title": "title",
            "brief": "brief",
            "incident": REPORT,
            "stages": [
                {
                    "brief": "stage",
                    "objectives": [{"text": "goal", "check": "private-probe"}],
                }
            ],
            "hints": [{"text": "hint"}],
            "debrief": "debrief",
            "phrases": [],
        }
        (folder / "quest.yaml").write_text(yaml.safe_dump(quest))
        for path in (root / "locales").glob("*/levels.json"):
            lang = path.parent.name
            messages = json.loads(path.read_text())
            messages.update(
                {
                    "test.skill": "Delayed departures",
                    "test.story": f"Late updates ({lang})",
                }
            )
            path.write_text(json.dumps(messages))
            values = {key: f"{lang} {key}" for key in quest_keys(quest)}
            (folder / f"i18n/{lang}.yaml").write_text(yaml.safe_dump(values))
    (root / "levels.yaml").write_text(yaml.safe_dump(levels))
    return Catalog(root)


def test_empty_section_and_unchanged_existing_levels(tmp_path):
    old = fixture_catalog(tmp_path / "old", incident=False)
    new = fixture_catalog(tmp_path / "new")
    assert all("incident" not in row for row in old.public_levels())
    assert old.public_levels() == new.public_levels()[:2]
    assert new.released == (*old.released, 131)
    assert old.opened({1}) == new.opened({1}) == {1, 2}
    for number in old.released:
        assert old.public(number) == new.public(number)
    quest = new.quests[131]
    assert set(INCIDENT_KEYS) <= quest_keys(quest)
    assert set(INCIDENT_KEYS).isdisjoint(quest_keys(old.quests[1]))
    for lang in new.resources.languages:
        assert set(INCIDENT_KEYS) <= new.messages[131][lang].keys()
    assert "review" not in new.public(131, exam=True)["incident"]


@pytest.mark.parametrize(
    "override",
    [
        {"company": " "},
        {"date": "2023-02-29"},
        {"date": "20240229"},
        {"source": "javascript:alert(1)"},
        {"source": "http://example.org/"},
        {"source": "https://user@example.org/"},
        {"source": "https://bad host/"},
        {"source": "https:///empty"},
        {"check": "unexpected"},
    ],
)
def test_bad_publication_metadata_is_rejected(override):
    with pytest.raises(ValueError):
        validate_incident({**REPORT, **override})


class QuietEngine(Engine):
    async def background(self):
        await asyncio.Event().wait()


async def test_reveal_and_pass_are_separate_and_preserve_progress(tmp_path):
    catalog = fixture_catalog(tmp_path / "catalog")
    store = Store(tmp_path / "profiles/progress.db")
    token = store.login("admin", store.bootstrap().read_text().strip(), "fixture")
    uid = store.session(token)["user_id"]
    store.finish(store.create_run(uid, 1, "normal"))
    store.reveal_briefing_hint(uid, 2, 3, confirmed=True)
    before = store.progress(uid)
    history = store.history(uid)
    runtime = SimpleNamespace(
        create=lambda run: None,
        teardown=lambda run: None,
        exec=lambda run, script, **kw: SimpleNamespace(
            returncode=int("private-probe" in script), stderr="", stdout=""
        ),
    )
    engine = QuietEngine(store, catalog, runtime)
    async with TestClient(
        TestServer(make_app(store, catalog, engine, base="/dq/"))
    ) as client:
        assert (await client.get("/dq/incidents")).status == 200
        assert (await client.get("/dq/assets/incidents.mjs")).status == 200
        assert (await client.get("/dq/api/incidents/131")).status == 401
        client.session.cookie_jar.update_cookies({COOKIE: token})
        assert (await client.get("/dq/api/incidents/1")).status == 400
        assert (await client.get("/dq/api/incidents/999")).status == 400
        state = await (await client.get("/dq/api/state")).json()
        briefing = await (await client.get("/dq/api/briefing/131")).json()
        level = state["levels"][-1]
        assert briefing["incident"] == {**level["incident"], "symptom": level["story"]}
        assert level["incident"]["scope"]["ru"] == "ru incident.scope"
        for text in (
            "Example Transit",
            "example.org",
            "incident.cause",
            "private-probe",
        ):
            assert text not in json.dumps([state, briefing])
        review = await (await client.get("/dq/api/incidents/131")).json()
        assert review == catalog.incident_review(131)
        assert REPORT.items() <= review.items()
        assert list(review["answers"]) == list(INCIDENT_QUESTIONS)
        for key in INCIDENT_QUESTIONS:
            for lang in catalog.resources.languages:
                assert review["answers"][key][lang] == f"{lang} incident.{key}"
        assert "private-probe" not in json.dumps(review)
        assert store.progress(uid) == before and store.history(uid) == history
        assert store.briefing_hint_count(uid, 131) == 0

        # Technical success alone controls completion, even after viewing the answer.
        run = await engine.start(uid, 131, "free")
        failed = await engine.poll(run, final=True)
        assert failed["status"] == "active" and store.progress(uid) == before
        active = await (await client.get("/dq/api/state")).json()
        assert "review" not in active["quest"]["incident"]
        runtime.exec = lambda *a, **kw: SimpleNamespace(
            returncode=0, stderr="", stdout=""
        )
        assert (await engine.poll(run, final=True))["status"] == "passed"
        passed = await (await client.get("/dq/api/state")).json()
        assert passed["quest"]["incident"]["review"] == review
        assert {row["level"] for row in passed["progress"]} == {1, 131}
        assert [row for row in passed["progress"] if row["level"] == 1] == before
        assert store.completions(uid, "campaign") == {1}
        assert store.briefing_hint_count(uid, 2) == 1
        assert (
            "review"
            not in (await (await client.get("/dq/api/briefing/131")).json())["incident"]
        )
