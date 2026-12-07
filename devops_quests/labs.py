"""Persistent learning workspaces, independent of quest attempts and scores."""

import asyncio
import hashlib
import logging
from pathlib import Path

import yaml

log = logging.getLogger(__name__)

MIN_INOTIFY_INSTANCES = 512
MIN_INOTIFY_WATCHES = 524288
INOTIFY_PROC_DIR = Path("/proc/sys/fs/inotify")


class LocalizedError(ValueError):
    def __init__(self, key, values):
        super().__init__(key)
        self.values = values


def check_inotify_limits(proc_dir=INOTIFY_PROC_DIR):
    try:
        instances = int((proc_dir / "max_user_instances").read_text())
        watches = int((proc_dir / "max_user_watches").read_text())
    except FileNotFoundError:
        return
    except (OSError, ValueError):
        log.debug("Could not read host inotify limits at %s", proc_dir, exc_info=True)
        return
    if instances < MIN_INOTIFY_INSTANCES or watches < MIN_INOTIFY_WATCHES:
        raise LocalizedError(
            "error.lab_inotify_limits",
            {
                "instances": instances,
                "min_instances": MIN_INOTIFY_INSTANCES,
                "watches": watches,
                "min_watches": MIN_INOTIFY_WATCHES,
            },
        )


class LabCatalog:
    def __init__(self, root):
        self.root = Path(root)
        self.profiles = yaml.safe_load((self.root / "labs/profiles.yaml").read_text())
        for name, profile in self.profiles.items():
            digest = hashlib.sha256(yaml.safe_dump(profile, sort_keys=True).encode())
            for relative in (
                "images.lock.json",
                "labs/images.lock.json",
                "labs/collections.lock.json",
                ".state/lab-images.json",
                ".state/built-image.json",
                ".state/kind-image.json",
                ".state/host-images.json",
                "devops_quests/lab_runtime.py",
                "devops_quests/lab_create.py",
                "devops_quests/runtime.py",
                "devops_quests/platform.py",
            ):
                path = self.root / relative
                if path.exists():
                    digest.update(path.read_bytes())
            for path in sorted((self.root / "labs/examples" / name).rglob("*")):
                if path.is_file():
                    digest.update(str(path.relative_to(self.root)).encode())
                    digest.update(path.read_bytes())
            profile["version"] += ":" + digest.hexdigest()[:16]

    def profile(self, name):
        if not isinstance(name, str) or name not in self.profiles:
            raise ValueError("error.lab_profile")
        return self.profiles[name]

    def public(self):
        return [
            dict(
                id=name,
                **{key: data[key] for key in ("title", "description", "version")},
            )
            for name, data in self.profiles.items()
        ]


class LabManager:
    def __init__(
        self, store, engine, catalog, factory, *, inotify_check=check_inotify_limits
    ):
        self.store, self.engine, self.catalog = store, engine, catalog
        self.factory = factory
        self.inotify_check = inotify_check
        self.tasks = {}

    def get(self, user, identifier):
        lab = self.store.lab(identifier, user)
        if not lab:
            raise ValueError("error.lab_missing")
        return lab

    async def create(self, user, profile):
        spec = self.catalog.profile(profile)
        async with self.engine.start_lock:
            if "kubernetes" in spec.get("services", ()):
                self.inotify_check()
            lab = self.store.save_lab(user, profile, spec["version"])
            return self._action(lab, "start", preflight_done=True)

    async def action(self, user, identifier, action, confirmation=None):
        if not isinstance(action, str) or action not in {
            "start",
            "stop",
            "reset",
            "delete",
        }:
            raise ValueError("error.request")
        async with self.engine.start_lock:
            lab = self.get(user, identifier)
            return self._action(lab, action, confirmation)

    def _action(self, lab, action, confirmation=None, *, preflight_done=False):
        identifier = lab["id"]
        if identifier in self.tasks:
            raise ValueError("error.lab_working")
        if action in {"reset", "delete"} and confirmation != identifier:
            raise ValueError("error.lab_confirm")
        spec = self.catalog.profile(lab["profile"])
        if action in {"start", "reset"}:
            if lab["version"] != spec["version"]:
                raise ValueError("error.lab_version")
            if action == "start" and lab["status"] == "running":
                return lab
            if not preflight_done and "kubernetes" in spec.get("services", ()):
                self.inotify_check()
            self.store.reserve_lab(lab)
        else:
            self.store.update_lab(
                lab, status="stopping" if action == "stop" else "deleting"
            )
        self.tasks[identifier] = asyncio.create_task(self._perform(lab, action))
        return self.get(lab["user_id"], identifier)

    async def _perform(self, lab, action):
        try:
            if action in {"stop", "reset", "delete"}:
                self.store.revoke_agent_tokens(lab["user_id"], "lab", lab["id"])
            runtime = self.factory(lab)
            if action in {"delete", "reset"}:
                await asyncio.to_thread(runtime.delete, lab)
            if action in {"start", "reset"}:
                await asyncio.to_thread(runtime.start, lab)
                self.store.update_lab(lab, status="running", slot=1, error="")
            else:
                if action == "stop":
                    await asyncio.to_thread(runtime.stop, lab)
                self.store.update_lab(
                    lab,
                    status="deleted" if action == "delete" else "stopped",
                    slot=0,
                    error="",
                )
        except Exception:
            self.store.revoke_agent_tokens(lab["user_id"], "lab", lab["id"])
            log.exception("Lab operation failed: %s %s", lab["id"], action)
            # Never delete saved work on failure, nor advertise free capacity
            # until the runtime has positively stopped all its resources.
            stopped = False
            try:
                self.store.revoke_agent_tokens(lab["user_id"], "lab", lab["id"])
                await asyncio.to_thread(self.factory(lab).stop, lab)
                stopped = True
            except Exception:
                log.exception("Lab could not be stopped: %s", lab["id"])
            self.store.update_lab(
                lab,
                status="error",
                slot=0 if stopped else 1,
                error="error.lab_operation",
            )
        finally:
            self.tasks.pop(lab["id"], None)

    async def recover(self):
        """A restart pauses saved work; it never destroys it or starts it silently."""
        for lab in self.store.labs():
            if not lab["slot"] and lab["status"] not in {
                "preparing",
                "stopping",
                "deleting",
            }:
                continue
            try:
                await asyncio.to_thread(self.factory(lab).stop, lab)
                self.store.update_lab(lab, status="stopped", slot=0, error="")
            except Exception:
                log.exception("Lab restart recovery failed: %s", lab["id"])
                self.store.update_lab(
                    lab, status="error", slot=1, error="error.lab_operation"
                )

    async def shutdown(self):
        if self.tasks:
            await asyncio.gather(*tuple(self.tasks.values()))
        await self.recover()

    async def stop_user(self, user):
        pending = [
            self.tasks[lab["id"]]
            for lab in self.store.labs(user)
            if lab["id"] in self.tasks
        ]
        if pending:
            await asyncio.gather(*pending)
        for lab in self.store.labs(user, occupied=True):
            await self.action(user, lab["id"], "stop")
        pending = [
            self.tasks[lab["id"]]
            for lab in self.store.labs(user)
            if lab["id"] in self.tasks
        ]
        if pending:
            await asyncio.gather(*pending)


class LabTerminalStore:
    """The shared PTY authenticates against Lab state, never a quest row."""

    def __init__(self, store):
        self.store, self.clock, self.session = store, store.clock, store.session

    def run(self, identifier, user):
        lab = self.store.lab(identifier, user)
        if lab:
            return dict(
                lab, status="active" if lab["status"] == "running" else lab["status"]
            )

    def update(self, lab, **fields):
        # Labs have no idle expiry or command scoring; PTY auth still touches
        # the user's login session via the shared TerminalHub implementation.
        pass


class ScopedLabTerminalEngine:
    def __init__(self, runtime):
        self.runtime = runtime

    def command(self, lab, text):
        pass
