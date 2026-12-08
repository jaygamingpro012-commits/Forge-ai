"""Conversations and streaming replies."""
from __future__ import annotations

import json
from typing import Iterator

from ..db import Database, new_id, now
from ..prompts import build_system_prompt
from ..providers import ChatMessage, ProviderError
from .projects import ProjectService
from .providers import ProviderService


class ChatService:
    def __init__(self, db: Database, projects: ProjectService, providers: ProviderService, history_messages: int):
        self.db = db
        self.projects = projects
        self.providers = providers
        self.history_messages = history_messages

    def list_conversations(self, project_id: str) -> list[dict]:
        self.projects.get(project_id)
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM conversations WHERE project_id=? ORDER BY created_at DESC", (project_id,)
            ).fetchall()
        return [dict(r) for r in rows]

    def create_conversation(self, project_id: str, title: str = "New chat") -> dict:
        self.projects.get(project_id)
        cid = new_id()
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO conversations (id, project_id, title, created_at) VALUES (?,?,?,?)",
                (cid, project_id, title[:80] or "New chat", now()),
            )
        return self.get_conversation(cid)

    def get_conversation(self, cid: str) -> dict:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM conversations WHERE id=?", (cid,)).fetchone()
        if row is None:
            raise KeyError(cid)
        return dict(row)

    def delete_conversation(self, cid: str) -> None:
        self.get_conversation(cid)
        with self.db.connect() as conn:
            conn.execute("DELETE FROM conversations WHERE id=?", (cid,))

    def messages(self, cid: str) -> list[dict]:
        self.get_conversation(cid)
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM messages WHERE conversation_id=? ORDER BY created_at", (cid,)
            ).fetchall()
        return [dict(r) for r in rows]

    def _store(self, cid: str, role: str, content: str, provider: dict | None = None, error: str | None = None) -> str:
        mid = new_id()
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO messages (id,conversation_id,role,content,provider_id,model,error,created_at)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (mid, cid, role, content, provider["id"] if provider else None,
                 provider["model"] if provider else None, error, now()),
            )
        return mid

    def stream_reply(self, cid: str, user_text: str, provider_id: str | None = None) -> Iterator[str]:
        """Store the user's message, stream the model's reply as SSE lines, then store the reply.

        Runs in a worker thread (Starlette iterates sync generators in a threadpool).
        """
        conv = self.get_conversation(cid)
        project = self.projects.get(conv["project_id"])
        history = self.messages(cid)
        if not history:
            with self.db.connect() as conn:
                conn.execute("UPDATE conversations SET title=? WHERE id=?", (user_text.strip()[:60] or "New chat", cid))
        self._store(cid, "user", user_text)

        provider_row, provider = self.providers.instance(provider_id)
        prompt = build_system_prompt(project, self.projects.tree(project["id"]))
        msgs = [ChatMessage("system", prompt)]
        for m in history[-self.history_messages:]:
            if m["role"] in ("user", "assistant") and not m["error"]:
                msgs.append(ChatMessage(m["role"], m["content"]))
        msgs.append(ChatMessage("user", user_text))

        def sse(event: str, data: dict) -> str:
            return f"event: {event}\ndata: {json.dumps(data)}\n\n"

        yield sse("start", {"provider": provider_row["name"], "model": provider_row["model"]})
        parts: list[str] = []
        try:
            for chunk in provider.stream_chat(msgs):
                parts.append(chunk)
                yield sse("token", {"text": chunk})
        except ProviderError as exc:
            reply = "".join(parts)
            mid = self._store(cid, "assistant", reply, provider_row, error=str(exc))
            yield sse("error", {"message": str(exc), "message_id": mid})
            return
        reply = "".join(parts)
        mid = self._store(cid, "assistant", reply, provider_row)
        self.projects.touch(project["id"])
        yield sse("done", {"message_id": mid})
