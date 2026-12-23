"""Quest transitions are driven by real sandbox checks, not editor text."""

import asyncio
import json
import logging
import random
import re
from subprocess import TimeoutExpired

logger = logging.getLogger(__name__)


class Engine:
    def __init__(self, store, catalog, runtime, max_bays=1):
        self.store, self.catalog, self.runtime = store, catalog, runtime
        self.max_bays = max_bays
        self.locks = {}
        self.start_lock = asyncio.Lock()
        self.preparing = set()
        self.keep_observations = {}
        self.aliases = json.loads((catalog.root / "images/aliases.json").read_text())

    def lock(self, run):
        return self.locks.setdefault(run["id"], asyncio.Lock())

    def keep_failures(self, run):
        """Live diagnostics are ephemeral; checks and stored goal booleans stay unchanged."""
        if not run or run["status"] != "active":
            return []
        stage, failures = self.keep_observations.get(run["id"], (None, []))
        return failures if stage == run["stage"] else []

    async def start(self, user, number=None, mode="normal", minutes=15, track=None):
        async with self.start_lock:
            return await self._start(user, number, mode, minutes, track)

    async def _start(self, user, number, mode, minutes, track):
        if (
            not isinstance(mode, str)
            or mode not in {"normal", "exam", "track", "free"}
            or not isinstance(minutes, int)
            or isinstance(minutes, bool)
            or not 1 <= minutes <= 120
            or (
                number is not None
                and (not isinstance(number, int) or isinstance(number, bool))
            )
        ):
            raise ValueError("error.invalid_exam")
        completed = {row["level"] for row in self.store.progress(user)}
        campaign = self.store.completions(user, "campaign")
        if mode == "exam":
            allowed = completed
        elif mode == "free":
            allowed = set(self.catalog.quests)
        elif mode == "track":
            if not isinstance(track, str):
                raise ValueError("error.track")
            qualified = campaign | self.store.completions(user, "track:" + track)
            allowed = self.catalog.opened(qualified, track)
        else:
            allowed = self.catalog.opened(campaign)
        if number is None and mode == "exam":
            number = random.SystemRandom().choice(sorted(allowed)) if allowed else None
        if number not in allowed:
            raise PermissionError("error.locked")
        active = self.store.active()
        if any(run["user_id"] == user for run in active):
            raise ValueError("error.active")
        if len(active) >= self.max_bays:
            raise ValueError("error.busy")
        run = self.store.create_run(
            user, number, mode, minutes, route=track if mode == "track" else ""
        )
        await self._prepare(run, initial=True)
        return self.store.run(run["id"], user)

    async def _prepare(self, run, *, initial=False):
        self.preparing.add(run["id"])
        try:
            if initial:
                await self._runtime_step(self.runtime.create, run)
            await self.setup_stage(run)
            if initial:
                self.store.ready(run)
        except (Exception, asyncio.CancelledError):
            self.store.update(
                run, status="setup_failed", ended=self.store.clock(), cleanup=True
            )
            try:
                await self._runtime_step(self._cleanup, run)
            except Exception:
                # Preserve the preparation error or cancellation for the caller.
                logger.exception("Failed setup still needs cleanup: %s", run["id"])
            raise
        finally:
            self.preparing.discard(run["id"])

    @staticmethod
    async def _runtime_step(operation, *args, **kwargs):
        # Cancelling to_thread cannot stop its worker. Drain it before teardown.
        task = asyncio.create_task(asyncio.to_thread(operation, *args, **kwargs))
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            await asyncio.gather(task, return_exceptions=True)
            raise

    def _cleanup(self, run):
        self.runtime.teardown(run)
        self.store.cleaned(run)

    def recover(self):
        """Reconcile interrupted and finished bays with the normal scoped teardown."""
        interrupted = self.store.active()
        for run in interrupted:
            self.store.update(
                run, status="interrupted", ended=self.store.clock(), cleanup=True
            )
        for run in self.store.pending_cleanup():
            try:
                self._cleanup(run)
            except Exception:
                logger.exception("Bay cleanup failed: %s", run["id"])

    async def setup_stage(self, run):
        self.keep_observations.pop(run["id"], None)
        script = self.catalog.script(run["level"], run["stage"], "setup")
        await self._runtime_step(
            self.runtime.exec,
            run,
            "set -euo pipefail\ncd ~/quest\n" + script,
            timeout=180,
        )
        quest = self.catalog.quests[run["level"]]
        facts = quest.get("immutable", {}).get(run["stage"], [])
        if facts:
            await self._runtime_step(self.runtime.capture_facts, run, facts)
        fields = {"stage": run["stage"], "goals": []} if run["stage"] else {}
        if run["mode"] != "exam":
            fields["events"] = run["events"] + [
                {
                    "who": (
                        "npc.maya",
                        "npc.noah",
                        "npc.ira",
                    )[run["stage"] % 3],
                    "text": self.catalog.text(
                        run["level"], quest["stages"][run["stage"]]["brief"]
                    ),
                    "at": self.store.clock(),
                }
            ]
        if fields:
            self.store.update(run, **fields)

    async def poll(self, run, final=False):
        async with self.lock(run):
            run = self.store.run(run["id"], run["user_id"])
            if run["status"] != "active" or run["id"] in self.preparing:
                return run
            now = self.store.clock()
            reason = (
                "expired"
                if run["deadline"] and now >= run["deadline"]
                else "idle"
                if now - run["activity"] >= 1800
                else None
            )
            if reason:
                self.store.update(run, status=reason, ended=now, cleanup=True)
                await self._runtime_step(self._cleanup, run)
                return self.store.run(run["id"], run["user_id"])
            quest = self.catalog.quests[run["level"]]
            if run["level"] in {78, 93, 121, 123}:
                await asyncio.to_thread(self.runtime.game_controls, run)
            if run["level"] in {75, 77, 85, 116, 117}:
                await asyncio.to_thread(self.runtime.observe, run)
            stage = quest["stages"][run["stage"]]
            goals = []
            failures = []
            for goal in stage["objectives"]:
                try:
                    result = await asyncio.to_thread(
                        self.runtime.exec,
                        run,
                        "set -euo pipefail\ncd ~/quest\n" + goal["check"],
                        check=False,
                        timeout=25,
                    )
                    passed = result.returncode == 0
                except TimeoutExpired as error:
                    result = error
                    passed = False
                if not passed:
                    failures.append(
                        self.failed_probe(
                            result,
                            len(goals),
                            self.catalog.messages[run["level"]]["en"],
                        )
                    )
                goals.append(passed)
            events = run["events"]
            active_ids = {active["id"] for active in self.store.active()}
            self.keep_observations = {
                key: value for key, value in self.keep_observations.items()
                if key in active_ids
            }
            self.keep_observations[run["id"]] = (
                run["stage"],
                [item for item in failures if stage["objectives"][item["objective"]].get("keep", False)],
            )
            if run["mode"] != "exam":
                for index, passed in enumerate(goals):
                    if passed and not stage["objectives"][index].get("keep", False) and (
                        index >= len(run["goals"]) or not run["goals"][index]
                    ):
                        objective = stage["objectives"][index]["text"]
                        events = events[-198:] + [
                            {
                                "who": "npc.noah",
                                "at": now,
                                "message": {
                                    "key": "npc.confirmed",
                                    "values": {
                                        "objective": self.catalog.text(
                                            run["level"], objective
                                        )
                                    },
                                },
                            }
                        ]
            self.store.update(run, goals=goals, events=events)
            if final:
                self.store.record_quest_check(
                    run,
                    [key for item in failures for key in item["diagnostic_keys"] or [
                        f"objective_{item['objective']}:{item['reason']}"
                    ]],
                )
            outcome = {"status": "failed", "stage": run["stage"], "remaining": failures}
            if all(goals):
                if run["stage"] + 1 < len(quest["stages"]):
                    await self._prepare(dict(run, stage=run["stage"] + 1, events=events))
                    outcome = {"status": "advanced"}
                elif final:
                    run = self.store.run(run["id"], run["user_id"])
                    run = self.store.finish(run, cleanup=True)
                    await self._runtime_step(self._cleanup, run)
                    run["check_result"] = {"status": "passed"}
                    return run
            result = self.store.run(run["id"], run["user_id"])
            if final:
                result["check_result"] = outcome
            return result

    async def stop(self, user):
        # Serialize against preparation/reset, then against objective probes.
        async with self.start_lock:
            run = self.store.run(user=user)
            if not run or run["status"] != "active":
                return run
            async with self.lock(run):
                run = self.store.run(run["id"], user)
                if run["status"] == "active":
                    self.store.revoke_agent_tokens(user, "quest", run["id"])
                    await self._runtime_step(self.runtime.teardown, run)
                    self.store.update(run, status="abandoned", ended=self.store.clock())
                return self.store.run(run["id"], user)

    async def reset(self, run):
        async with self.start_lock:
            async with self.lock(run):
                run = self.store.run(run["id"], run["user_id"])
                if run["status"] != "active":
                    raise ValueError("error.no_active")
                self.store.revoke_agent_tokens(run["user_id"], "quest", run["id"])
                self.preparing.add(run["id"])
                try:
                    await self._runtime_step(self.runtime.teardown, run)
                    self.store.reset_run(run)
                finally:
                    self.preparing.discard(run["id"])
            fresh = await self._start(
                run["user_id"],
                run["level"],
                run["mode"],
                max(1, int((run["deadline"] - run["started"]) / 60))
                if run["deadline"]
                else 15,
                run.get("route") or None,
            )
            self.store.update(fresh, resets=run["resets"] + 1)
            return self.store.run(fresh["id"], fresh["user_id"])

    def hint(self, run):
        if run["id"] in self.preparing:
            raise ValueError("error.preparing")
        if run["mode"] == "exam":
            raise PermissionError("error.exam_hint")
        if run["status"] != "active":
            raise ValueError("error.no_active")
        return self.store.reveal_run_hint(run)

    @classmethod
    def failed_probe(cls, result, objective, messages):
        timed_out = isinstance(result, TimeoutExpired)
        streams = []
        for stream in (result.stderr, result.stdout):
            if isinstance(stream, bytes):
                stream = stream.decode("utf-8", errors="replace")
            cleaned = cls.redact(re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", stream or ""))
            streams.append("".join(char for char in cleaned if char.isprintable() or char in "\n\t"))

        # Capture streams independently before bounding the collapsed detail.
        keys = dict.fromkeys(
            key for stream in streams for key in re.findall(r"\[DQ:([a-z0-9_]+)\]", stream)
            if "diagnostics." + key in messages
        )
        detail = "\n".join(stream for stream in streams if stream)[:2000]
        return {
            "objective": objective,
            "code": None if timed_out else result.returncode,
            "detail": detail,
            "reason": "checks.cause.timeout" if timed_out else cls.probe_reason(detail),
            "diagnostic_keys": list(keys),
        }

    @staticmethod
    def probe_reason(detail):
        value = detail.lower()
        for key, markers in (
            (
                "timeout",
                (
                    "timed out",
                    "timeout",
                    "deadline exceeded",
                    "exceeded its progress deadline",
                ),
            ),
            ("denied", ("forbidden", "permission denied", "unauthorized")),
            ("missing", ("notfound", "not found", "no such file")),
            ("not_ready", ("not ready", "not available", "unavailable")),
            (
                "configuration",
                (
                    "invalid configuration",
                    "configuration is invalid",
                    "unsupported argument",
                    "missing required argument",
                ),
            ),
        ):
            if any(marker in value for marker in markers):
                return "checks.cause." + key
        return "checks.cause.unsatisfied" if detail else "checks.cause.no_detail"

    @staticmethod
    def redact(line):
        value = r"(?:\"[^\"]*\"|'[^']*'|[^\s,;]+)"
        line = re.sub(
            r"(?i)((?:password|token|secret|api[_-]?key)\s*[=:]\s*)" + value,
            r"\1[REDACTED]",
            line,
        )
        line = re.sub(
            r"(?i)(--(?:password|token|secret|api[-_]?key)(?:=|\s+))" + value,
            r"\1[REDACTED]",
            line,
        )
        return re.sub(r"(?i)(Bearer\s+)\S+", r"\1[REDACTED]", line)

    def command(self, run, line):
        # Store a short learning trace, never full terminal output or credentials.
        if not line.strip():
            return
        line = self.redact(line)
        tokens = re.findall(r"[A-Za-z_][A-Za-z_0-9-]*", line)
        classified = {self.aliases.get(token, token) for token in tokens}
        if any(
            command in classified
            for command in (
                "kubectl",
                "ansible",
                "tofu",
                "helm",
                "curl",
                "ssh",
                "vim",
                "nano",
                "cat",
                "sed",
                "kill",
                "docker",
            )
        ):
            commands = run["commands"][-199:] + [line[:500]]
            self.store.update(
                run,
                commands=commands,
                **(
                    {"activity": self.store.clock()}
                    if run["status"] == "active"
                    else {}
                ),
            )
        elif run["status"] == "active":
            self.store.update(run, activity=self.store.clock())

    async def background(self):
        while True:
            try:
                runs = self.store.active()
            except Exception:
                logger.exception("Cannot list active bays; retrying next poll")
                runs = []
            for run in runs:
                try:
                    await self.poll(run)
                except Exception:
                    self.keep_observations.pop(run["id"], None)
                    logger.exception("Bay probe failed: %s", run["id"])
                    # Keep a failed probe distinct from a solved objective.
                    try:
                        current = self.store.run(run["id"], run["user_id"])
                        if current and current["status"] == "active":
                            self.store.update(current, goals=[])
                    except Exception:
                        logger.exception("Cannot clear failed probe: %s", run["id"])
            await asyncio.sleep(2.5)
