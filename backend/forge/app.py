"""HTTP API and static frontend.

Built on Starlette (the framework FastAPI is built on) with pydantic validation.
All routes live under /api; the browser UI is served from /.
"""
from __future__ import annotations

import hmac
import json
import logging
import os
from pathlib import Path

from pydantic import ValidationError
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from .config import Settings, load_settings
from .db import Database
from .services.chat import ChatService
from .services.projects import FRAMEWORKS, ProjectError, ProjectIn, ProjectService
from .services.providers import ProviderIn, ProviderService

log = logging.getLogger("forge")
FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"


class Services:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.db = Database(settings.db_path)
        self.projects = ProjectService(self.db, settings.projects_dir, settings.max_file_bytes)
        self.providers = ProviderService(self.db, settings)
        self.chat = ChatService(self.db, self.projects, self.providers, settings.history_messages)


# ---- helpers --------------------------------------------------------------
async def body_json(request: Request) -> dict:
    try:
        data = await request.json()
    except (json.JSONDecodeError, ValueError):
        raise ProjectError("request body must be JSON")
    if not isinstance(data, dict):
        raise ProjectError("request body must be a JSON object")
    return data


def svc(request: Request) -> Services:
    return request.app.state.services


class AuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        token = request.app.state.services.settings.auth_token
        path = request.url.path
        if token and path.startswith("/api/") and path != "/api/health":
            header = request.headers.get("authorization", "")
            supplied = header[7:] if header.lower().startswith("bearer ") else ""
            if not hmac.compare_digest(supplied.encode(), token.encode()):
                return JSONResponse({"error": "unauthorized"}, status_code=401)
        return await call_next(request)


async def handle_errors(request: Request, exc: Exception) -> Response:
    if isinstance(exc, ValidationError):
        msg = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
        return JSONResponse({"error": msg}, status_code=400)
    if isinstance(exc, (KeyError, FileNotFoundError)):
        return JSONResponse({"error": f"not found: {exc.args[0] if exc.args else ''}"}, status_code=404)
    if isinstance(exc, ValueError):
        return JSONResponse({"error": str(exc)}, status_code=400)
    log.exception("unhandled error", exc_info=exc)
    return JSONResponse({"error": "internal server error"}, status_code=500)


# ---- routes ---------------------------------------------------------------
async def health(request: Request):
    return JSONResponse({"ok": True})


async def meta(request: Request):
    return JSONResponse({"frameworks": FRAMEWORKS, "phase": 1})


async def projects_list(request: Request):
    return JSONResponse(svc(request).projects.list())


async def projects_create(request: Request):
    data = ProjectIn(**await body_json(request))
    return JSONResponse(svc(request).projects.create(data), status_code=201)


async def project_detail(request: Request):
    s, pid = svc(request), request.path_params["pid"]
    if request.method == "GET":
        return JSONResponse(s.projects.get(pid) | {"history": s.projects.history(pid, 30)})
    if request.method == "PUT":
        return JSONResponse(s.projects.update(pid, ProjectIn(**await body_json(request))))
    # DELETE requires explicit confirmation, typed as the project name.
    project = s.projects.get(pid)
    if request.query_params.get("confirm") != project["name"]:
        raise ProjectError("to delete, pass ?confirm=<exact project name>")
    s.projects.delete(pid)
    return JSONResponse({"deleted": pid})


async def files_tree(request: Request):
    return JSONResponse(svc(request).projects.tree(request.path_params["pid"]))


async def file_ops(request: Request):
    s, pid = svc(request), request.path_params["pid"]
    rel = request.query_params.get("path", "")
    if request.method == "GET":
        return JSONResponse({"path": rel, "content": s.projects.read_file(pid, rel)})
    if request.method == "PUT":
        data = await body_json(request)
        content = data.get("content")
        if not isinstance(content, str):
            raise ProjectError("content must be a string")
        return JSONResponse(s.projects.write_file(pid, rel, content))
    if request.query_params.get("confirm") != "true":
        raise ProjectError("deleting a file needs ?confirm=true")
    s.projects.delete_file(pid, rel)
    return JSONResponse({"deleted": rel})


async def conversations(request: Request):
    s, pid = svc(request), request.path_params["pid"]
    if request.method == "GET":
        return JSONResponse(s.chat.list_conversations(pid))
    data = await body_json(request) if await request.body() else {}
    return JSONResponse(s.chat.create_conversation(pid, str(data.get("title", "New chat"))), status_code=201)


async def conversation_detail(request: Request):
    s, cid = svc(request), request.path_params["cid"]
    if request.method == "DELETE":
        s.chat.delete_conversation(cid)
        return JSONResponse({"deleted": cid})
    return JSONResponse(s.chat.get_conversation(cid) | {"messages": s.chat.messages(cid)})


async def conversation_send(request: Request):
    s, cid = svc(request), request.path_params["cid"]
    data = await body_json(request)
    text = data.get("message")
    if not isinstance(text, str) or not text.strip():
        raise ProjectError("message must be a non-empty string")
    provider_id = data.get("provider_id") or None
    s.chat.get_conversation(cid)  # 404 before streaming starts
    if provider_id:
        s.providers.get(provider_id)
    return StreamingResponse(
        s.chat.stream_reply(cid, text, provider_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


async def providers(request: Request):
    s = svc(request)
    if request.method == "GET":
        return JSONResponse(s.providers.list())
    return JSONResponse(s.providers.create(ProviderIn(**await body_json(request))), status_code=201)


async def provider_detail(request: Request):
    s, prid = svc(request), request.path_params["prid"]
    if request.method == "PUT":
        return JSONResponse(s.providers.update(prid, ProviderIn(**await body_json(request))))
    s.providers.delete(prid)
    return JSONResponse({"deleted": prid})


async def provider_health(request: Request):
    from starlette.concurrency import run_in_threadpool

    _, instance = svc(request).providers.instance(request.path_params["prid"])
    return JSONResponse(await run_in_threadpool(instance.health))


def create_app(settings: Settings | None = None) -> Starlette:
    settings = settings or load_settings()
    if not settings.auth_token and os.environ.get("FORGE_ALLOW_NO_AUTH") != "1":
        raise SystemExit(
            "FORGE_AUTH_TOKEN is not set. Set a long random token (the UI asks for it), "
            "or set FORGE_ALLOW_NO_AUTH=1 for a machine nobody else can reach."
        )
    api = [
        Route("/api/health", health),
        Route("/api/meta", meta),
        Route("/api/projects", projects_list, methods=["GET"]),
        Route("/api/projects", projects_create, methods=["POST"]),
        Route("/api/projects/{pid}", project_detail, methods=["GET", "PUT", "DELETE"]),
        Route("/api/projects/{pid}/tree", files_tree),
        Route("/api/projects/{pid}/file", file_ops, methods=["GET", "PUT", "DELETE"]),
        Route("/api/projects/{pid}/conversations", conversations, methods=["GET", "POST"]),
        Route("/api/conversations/{cid}", conversation_detail, methods=["GET", "DELETE"]),
        Route("/api/conversations/{cid}/messages", conversation_send, methods=["POST"]),
        Route("/api/providers", providers, methods=["GET", "POST"]),
        Route("/api/providers/{prid}", provider_detail, methods=["PUT", "DELETE"]),
        Route("/api/providers/{prid}/health", provider_health),
    ]
    routes = api + [Mount("/", app=StaticFiles(directory=FRONTEND_DIR, html=True), name="ui")]
    app = Starlette(
        routes=routes,
        middleware=[Middleware(AuthMiddleware)],
        exception_handlers={Exception: handle_errors, ValueError: handle_errors,
                            KeyError: handle_errors, FileNotFoundError: handle_errors},
    )
    app.state.services = Services(settings)
    return app
