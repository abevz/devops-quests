"""Loopback HTTP API and authenticated WebSocket-to-container PTY bridge."""

import asyncio
import contextlib
import logging
import sqlite3
import time
from urllib.parse import quote, urlsplit

from aiohttp import web

from .agent_mcp import AgentMCP, CHALLENGE, target_params
from .catalog import TRACKS
from .release_info import BuildInfo, UpdateChecker
from .scoring import POLICY
from .terminal import TerminalHub

COOKIE = "devops_quests_session"
logger = logging.getLogger(__name__)


def make_app(
    store,
    catalog,
    engine,
    base="/",
    hosts=("127.0.0.1", "localhost"),
    public_origin=None,
    labs=None,
    build=None,
    updates=None,
):
    base = "/" + base.strip("/") + "/" if base.strip("/") else "/"
    prefix = base.rstrip("/")
    build = build or BuildInfo.read(catalog.root)
    updates = updates or UpdateChecker.from_environment(store.path.parent)

    agent = AgentMCP(store, catalog, engine, labs, build.version)
    mcp_path = prefix + "/api/mcp"

    if public_origin:
        public = urlsplit(public_origin)
        if (
            public.scheme not in {"http", "https"}
            or public.hostname not in hosts
            or public.path
            or public.query
            or public.fragment
            or public.username
            or public.password
        ):
            raise ValueError("Public origin must be an exact allowed HTTP(S) origin")

    def origin_allowed(request):
        expected = public_origin or request.scheme + "://" + request.host
        return request.headers.get("Origin") == expected

    async def mcp(request):
        if "Origin" in request.headers and not origin_allowed(request):
            raise web.HTTPForbidden()
        if request.method != "POST":
            raise web.HTTPMethodNotAllowed(request.method, ["POST"])
        if COOKIE in request.cookies:
            raise web.HTTPUnauthorized(headers=CHALLENGE)
        return await agent.handle_mcp_request(request)

    @web.middleware
    async def security(request, handler):
        if request.url.host not in hosts:
            raise web.HTTPForbidden(text="Unknown host")
        try:
            if request.path == mcp_path:
                response = await handler(request)
            else:
                public = request.path in {
                    prefix + "/",
                    prefix + "/interview",
                    prefix + "/incidents",
                    prefix + "/profile",
                    prefix + "/guides",
                    prefix + "/labs",
                    prefix + "/api/login",
                    prefix + "/api/locales",
                } or request.path.startswith(prefix + "/assets/")
                token = request.cookies.get(COOKIE)
                session = await asyncio.to_thread(store.session, token)
                request["session"] = session
                if not public and not session:
                    raise web.HTTPUnauthorized(text="Please sign in.")
                if request.method not in {"GET", "HEAD", "OPTIONS"}:
                    if not origin_allowed(request):
                        raise web.HTTPForbidden(text="Origin rejected.")
                    if (
                        session
                        and request.path != prefix + "/api/login"
                        and request.headers.get("X-CSRF-Token") != session["csrf"]
                    ):
                        raise web.HTTPForbidden(text="CSRF token rejected.")
                    if session:
                        await asyncio.to_thread(store.session, token, touch=True)
                response = await handler(request)
        except (ValueError, KeyError, PermissionError) as error:
            detail = {
                "key": str(error)
                if str(error) in catalog.resources.ui["en"]
                else "error.request"
            }
            values = getattr(error, "values", None)
            if values is not None:
                detail["values"] = values
            response = web.json_response(
                {"error": detail},
                status=403 if isinstance(error, PermissionError) else 400,
            )
        except sqlite3.IntegrityError:
            response = web.json_response(
                {"error": {"key": "error.user_exists"}}, status=400
            )
        except web.HTTPException as error:
            if 300 <= error.status < 400:
                response = web.Response(status=error.status, headers=error.headers)
            else:
                codes = {
                    401: "error.unauthorized",
                    403: "error.origin",
                    404: "error.not_found",
                    400: "error.request",
                    429: "error.rate_limit",
                }
                response = web.json_response(
                    {"error": {"key": codes.get(error.status, "error.request")}},
                    status=error.status,
                    headers={
                        key: error.headers[key]
                        for key in ("Allow", "WWW-Authenticate", "Retry-After")
                        if key in error.headers
                    },
                )
        except Exception:
            logger.exception("Request failed")
            response = web.json_response(
                {"error": {"key": "error.operation"}},
                status=500,
            )
        response.headers.update(
            {
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
                "Cache-Control": "no-store",
                "X-Frame-Options": "DENY",
                "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'self'; frame-ancestors 'none'",
            }
        )
        return response

    app = web.Application(middlewares=[security], client_max_size=16 * 1024)
    app["base"] = base
    terminals = TerminalHub(store, engine)
    app.on_shutdown.append(terminals.shutdown)
    hint_requests = {}

    def limit_hints(request):
        user = request["session"]["user_id"]
        now = time.monotonic()
        start, count = hint_requests.get(user, (now, 0))
        if now - start >= 60:
            start, count = now, 0
        if count >= 30:
            raise web.HTTPTooManyRequests()
        hint_requests[user] = (start, count + 1)

    async def index(request):
        return web.FileResponse(catalog.root / "web" / "index.html")

    async def asset(request):
        name = request.match_info["name"]
        # Restrict static content; quest setup/check/reference files are never served.
        allowed = {
            "app.js",
            "theme.js",
            "agent-mcp.mjs",
            "styles.css",
            "terminal.js",
            "controls.mjs",
            "diagnostics.mjs",
            "interview.mjs",
            "incidents.mjs",
            "navigation.mjs",
            "play.mjs",
            "reference.mjs",
            "locale.mjs",
            "score-preview.mjs",
            "metrics.mjs",
            "profile-stats.mjs",
            "diagrams.mjs",
            "vendor/terminal.js",
            "vendor/markdown.js",
            "vendor/mermaid.js",
            "vendor/locale.js",
            "vendor/xterm.css",
        }
        if name not in allowed:
            raise web.HTTPNotFound()
        return web.FileResponse(catalog.root / "web" / name)

    def guide_payload(name):
        if name not in catalog.guides:
            raise web.HTTPNotFound()
        wiki = {}
        for alias, section in catalog.guides.items():
            path = section["source"].removesuffix(".md")
            for source in (path, path.rsplit("/", 1)[-1]):
                wiki[source + "#" + section["heading"]] = (
                    prefix + "/guide/" + quote(alias, safe="")
                )
        return {**catalog.guide(name), "wiki": wiki}

    async def guide(request):
        name = request.match_info["name"]
        if name not in catalog.guides:
            raise web.HTTPNotFound()
        raise web.HTTPFound(prefix + "/guides#guide=" + quote(name, safe=""))

    async def guide_content(request):
        return web.json_response(guide_payload(request.match_info["name"]))

    async def login(request):
        data = await request.json()
        token = await asyncio.to_thread(
            store.login,
            str(data.get("name", ""))[:64],
            str(data.get("password", "")),
            request.remote or "local",
        )
        if not token:
            return web.json_response({"error": {"key": "error.login"}}, status=401)
        response = web.json_response({"ok": True})
        response.set_cookie(
            COOKIE,
            token,
            httponly=True,
            samesite="Strict",
            path=base,
            max_age=24 * 3600,
            secure=public_origin.startswith("https://")
            if public_origin
            else request.secure,
        )
        return response

    async def logout(request):
        store.logout(request.cookies.get(COOKIE))
        response = web.json_response({"ok": True})
        response.del_cookie(COOKIE, path=base)
        return response

    async def state(request):
        user = request["session"]
        progress = store.progress(user["user_id"])
        campaign = store.completions(user["user_id"], "campaign")
        opened = catalog.opened(campaign)
        levels = [
            dict(
                level,
                implemented=level["id"] in catalog.quests,
                opened=level["id"] in opened,
            )
            for level in catalog.public_levels()
        ]
        run = store.run(user=user["user_id"])
        result = {
            "user": {"name": user["name"], "admin": bool(user["admin"])},
            "csrf": user["csrf"],
            "build": build.payload(),
            "levels": levels,
            "progress": progress,
            "exams": store.exams(user["user_id"]),
            "history": store.history(user["user_id"]),
            "run": run,
            "labs": store.labs(user["user_id"]) if labs else [],
            "base": base,
            "preferences": store.preferences(user["user_id"]),
            "scoring": POLICY,
            "campaign_completed": sorted(campaign),
            "attempted_levels": store.attempted(user["user_id"]),
            "track_opened": {
                track: sorted(
                    catalog.opened(
                        campaign | store.completions(user["user_id"], "track:" + track),
                        track,
                    )
                )
                for track in TRACKS
            },
        }
        if run:
            run["keep_failures"] = engine.keep_failures(run)
            if run["status"] == "passed":
                run["score_details"] = store.score_details(run)
            run["preparing"] = run["id"] in engine.preparing
            result["quest"] = catalog.public(
                run["level"],
                run["hints"],
                run["status"] == "passed",
                run["mode"] == "exam",
            )
        return web.json_response(result)

    async def update_notice(request):
        if not request["session"]["admin"]:
            raise PermissionError("error.admin")
        return web.json_response({"update": updates.notice(build)})

    async def interview(request):
        completed = {
            row["level"] for row in store.progress(request["session"]["user_id"])
        }
        return web.json_response(catalog.interview(completed))

    async def lab_index(request):
        if not labs:
            raise ValueError("error.lab_unavailable")
        return web.json_response(
            {
                "profiles": labs.catalog.public(),
                "saved": store.labs(request["session"]["user_id"]),
            }
        )

    async def lab_create(request):
        if not labs:
            raise ValueError("error.lab_unavailable")
        data = await request.json()
        if not isinstance(data, dict):
            raise web.HTTPBadRequest()
        return web.json_response(
            await labs.create(request["session"]["user_id"], data.get("profile"))
        )

    async def lab_action(request):
        if not labs:
            raise ValueError("error.lab_unavailable")
        data = await request.json()
        if not isinstance(data, dict):
            raise web.HTTPBadRequest()
        return web.json_response(
            await labs.action(
                request["session"]["user_id"],
                request.match_info["identifier"],
                data.get("action"),
                data.get("confirmation"),
            )
        )

    async def lab_terminal(request):
        if not labs or not origin_allowed(request):
            raise web.HTTPForbidden()
        from .labs import LabTerminalStore, ScopedLabTerminalEngine

        lab = labs.get(request["session"]["user_id"], request.match_info["identifier"])
        if lab["status"] != "running":
            raise ValueError("error.lab_inactive")
        return await terminals.serve(
            request,
            lab,
            request.cookies.get(COOKIE),
            store=LabTerminalStore(store),
            engine=ScopedLabTerminalEngine(labs.factory(lab)),
        )

    async def locales(request):
        return web.json_response(
            {
                "languages": catalog.resources.languages,
                "messages": catalog.resources.ui,
                "metadata": catalog.resources.metadata,
            }
        )

    async def preferences(request):
        data = await request.json()
        values = catalog.resources.preferences(
            data.get("primary"), data.get("translation")
        )
        return web.json_response(
            store.set_preferences(
                request["session"]["user_id"], values["primary"], values["translation"]
            )
        )

    def active(request):
        user = request["session"]
        run = store.run(user=user["user_id"])
        if not run or run["status"] != "active":
            raise ValueError("error.start")
        if run["id"] in engine.preparing:
            raise ValueError("error.preparing")
        return run

    async def start(request):
        data = await request.json()
        result = await engine.start(
            request["session"]["user_id"],
            data.get("level"),
            data.get("mode", "normal"),
            data.get("minutes", 15),
            track=data.get("track"),
        )
        return web.json_response(result)

    async def incident_review(request):
        return web.json_response(catalog.incident_review(int(request.match_info["number"])))

    async def briefing(request):
        number = int(request.match_info["number"])
        result = catalog.briefing(number)
        user = request["session"]["user_id"]
        completed = number in store.completed_any(user)
        count = (
            len(catalog.quests[number]["hints"])
            if completed
            else store.briefing_hint_count(user, number)
        )
        result["hints"] = catalog.public(number, count)["hints"]
        result["hint_access"] = {
            "completed": completed,
            "count": count,
            "total": min(len(catalog.quests[number]["hints"]), POLICY["hint_limit"]),
        }
        result["best"] = next(
            (row for row in store.progress(user) if row["level"] == number), None
        )
        return web.json_response(result)

    async def briefing_hint(request):
        number = int(request.match_info["number"])
        catalog.briefing(number)
        limit_hints(request)
        data = await request.json()
        store.reveal_briefing_hint(
            request["session"]["user_id"],
            number,
            len(catalog.quests[number]["hints"]),
            data.get("confirmed") is True,
        )
        return await briefing(request)

    async def guides(request):
        return web.json_response({"groups": catalog.guide_index()})

    async def stop(request):
        return web.json_response(await engine.stop(request["session"]["user_id"]))

    async def check(request):
        run = active(request)
        store.update(run, activity=store.clock())
        return web.json_response(await engine.poll(run, final=True))

    async def reset(request):
        return web.json_response(await engine.reset(active(request)))

    async def hint(request):
        limit_hints(request)
        return web.json_response(engine.hint(active(request)))

    async def topology(request):
        run = store.run(user=request["session"]["user_id"])
        if not run or run["status"] != "active" or run["id"] in engine.preparing:
            return web.json_response({"nodes": []})
        nodes = await asyncio.to_thread(engine.runtime.topology, run)
        return web.json_response({"nodes": nodes})

    async def add_user(request):
        data = await request.json()
        await asyncio.to_thread(
            store.add_user,
            data.get("name", ""),
            data.get("password", ""),
            request["session"],
        )
        return web.json_response({"ok": True})

    async def users(request):
        rows = await asyncio.to_thread(store.users, request["session"])
        return web.json_response({"users": rows})

    async def profile_stats(request):
        user_id = request["session"]["user_id"]
        return web.json_response(await asyncio.to_thread(store.user_stats, user_id))

    def mcp_url(request):
        return (public_origin or f"{request.scheme}://{request.host}") + mcp_path

    async def agent_token(request):
        user = request["session"]["user_id"]
        if request.method == "GET":
            kind, identifier = target_params(dict(request.query))
            if not agent.owned_target(user, kind, identifier):
                raise web.HTTPNotFound()
            token = store.active_agent_token(user, kind, identifier)
            return web.json_response(
                {
                    "active": token is not None,
                    "token": token,
                    "mcp_url": mcp_url(request),
                }
            )
        data = await request.json()
        kind, identifier = target_params(data)
        if data.get("mode", "read_only") != "read_only":
            raise ValueError("error.request")
        agent.issuance.check(user)
        target = agent.live_target(user, kind, identifier)
        async with engine.lock(target) if kind == "quest" else contextlib.nullcontext():
            agent.live_target(user, kind, identifier)
            meta = store.create_agent_token(
                user, kind, identifier, session_token=request.cookies[COOKIE]
            )
        token = meta.pop("token")
        return web.json_response(
            {"token": token, "meta": meta, "mcp_url": mcp_url(request)}
        )

    async def revoke_agent_token(request):
        user = request["session"]["user_id"]
        kind, identifier = target_params(await request.json())
        if not agent.owned_target(user, kind, identifier):
            raise web.HTTPNotFound()
        return web.json_response(
            {"revoked": store.revoke_agent_tokens(user, kind, identifier)}
        )

    async def metrics(request):
        if not request["session"]["admin"]:
            raise PermissionError("error.admin")
        return web.json_response(await asyncio.to_thread(store.quest_metrics))

    async def password(request):
        data = await request.json()
        if "user_id" in data and data["user_id"] != request["session"]["user_id"]:
            raise PermissionError("error.admin")
        await asyncio.to_thread(
            store.change_password,
            request["session"],
            request.cookies.get(COOKIE),
            data.get("current"),
            data.get("password"),
            data.get("confirmation"),
        )
        return web.json_response({"ok": True})

    def target(data):
        value = data.get("user_id")
        if not isinstance(value, int) or isinstance(value, bool) or value < 1:
            raise ValueError("error.request")
        return value

    async def reset_password(request):
        data = await request.json()
        await asyncio.to_thread(
            store.reset_password, request["session"], target(data), data.get("password")
        )
        return web.json_response({"ok": True})

    async def enabled(request):
        data = await request.json()
        user_id = target(data)
        await asyncio.to_thread(
            store.set_enabled, request["session"], user_id, data.get("enabled")
        )
        if data.get("enabled") is False:
            await engine.stop(user_id)
            if labs:
                await labs.stop_user(user_id)
        return web.json_response({"ok": True})

    async def terminal(request):
        if not origin_allowed(request):
            raise web.HTTPForbidden(text="Origin rejected.")
        run = await asyncio.to_thread(active, request)
        return await terminals.serve(request, run, request.cookies.get(COOKIE))

    app.router.add_get(prefix + "/", index)
    app.router.add_get(prefix + "/assets/{name:.*}", asset)
    app.router.add_get(prefix + "/guide/{name}", guide)
    app.router.add_get(prefix + "/api/guide/{name}", guide_content)
    app.router.add_get(prefix + "/interview", index)
    app.router.add_get(prefix + "/incidents", index)
    app.router.add_get(prefix + "/api/incidents/{number:\\d+}", incident_review)
    app.router.add_get(prefix + "/profile", index)
    app.router.add_get(prefix + "/guides", index)
    app.router.add_get(prefix + "/labs", index)
    app.router.add_get(prefix + "/api/labs", lab_index)
    app.router.add_post(prefix + "/api/labs", lab_create)
    app.router.add_post(prefix + "/api/labs/{identifier:[a-f0-9]{24}}", lab_action)
    app.router.add_get(
        prefix + "/api/labs/{identifier:[a-f0-9]{24}}/terminal", lab_terminal
    )
    app.router.add_get(prefix + "/api/briefing/{number:\\d+}", briefing)
    app.router.add_post(prefix + "/api/briefing/{number:\\d+}/hint", briefing_hint)
    app.router.add_get(prefix + "/api/locales", locales)
    app.router.add_get(prefix + "/api/updates", update_notice)
    app.router.add_route("*", mcp_path, mcp)
    for path, method, handler in [
        ("login", "POST", login),
        ("logout", "POST", logout),
        ("state", "GET", state),
        ("interview", "GET", interview),
        ("guides", "GET", guides),
        ("start", "POST", start),
        ("stop", "POST", stop),
        ("check", "POST", check),
        ("reset", "POST", reset),
        ("hint", "POST", hint),
        ("topology", "GET", topology),
        ("users", "POST", add_user),
        ("users", "GET", users),
        ("admin/metrics", "GET", metrics),
        ("profile/stats", "GET", profile_stats),
        ("agent/token", "GET", agent_token),
        ("agent/token", "POST", agent_token),
        ("agent/token/revoke", "POST", revoke_agent_token),
        ("users/reset", "POST", reset_password),
        ("users/enabled", "POST", enabled),
        ("password", "POST", password),
        ("preferences", "POST", preferences),
        ("terminal", "GET", terminal),
    ]:
        app.router.add_route(method, prefix + "/api/" + path, handler)

    async def context(_):
        if labs:
            await labs.recover()
        stopping = False

        def watch_poll(task):
            if not stopping:
                error = None if task.cancelled() else task.exception()
                logger.error("Bay polling stopped unexpectedly", exc_info=error)

        task = asyncio.create_task(engine.background())
        task.add_done_callback(watch_poll)
        update_task = asyncio.create_task(updates.run())
        try:
            yield
        finally:
            stopping = True
            task.cancel()
            update_task.cancel()
            try:
                results = await asyncio.gather(task, update_task, return_exceptions=True)
                for result in results:
                    if isinstance(result, Exception):
                        logger.error("Background task failed", exc_info=result)
                await asyncio.to_thread(engine.recover)
            except Exception:
                logger.exception("Bay recovery failed during shutdown")
            finally:
                if labs:
                    await labs.shutdown()

    app.cleanup_ctx.append(context)
    return app
