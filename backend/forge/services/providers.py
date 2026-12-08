"""Stored model-provider configurations (no secrets: keys stay in env vars)."""
from __future__ import annotations

import re

from pydantic import BaseModel, Field, field_validator

from ..config import Settings
from ..db import Database, new_id, now
from ..providers import PROVIDER_KINDS, ModelProvider, build_provider


class ProviderIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    kind: str = "openai_compatible"
    base_url: str = Field(min_length=1, max_length=300)
    model: str = Field(min_length=1, max_length=200)
    api_key_env: str = Field(default="", max_length=80)
    is_default: bool = False

    @field_validator("kind")
    @classmethod
    def _kind(cls, v: str) -> str:
        if v not in PROVIDER_KINDS:
            raise ValueError(f"kind must be one of {sorted(PROVIDER_KINDS)}")
        return v

    @field_validator("base_url")
    @classmethod
    def _url(cls, v: str) -> str:
        if not re.match(r"^https?://", v):
            raise ValueError("base_url must start with http:// or https://")
        return v.rstrip("/")

    @field_validator("api_key_env")
    @classmethod
    def _env(cls, v: str) -> str:
        if v and not re.fullmatch(r"[A-Z_][A-Z0-9_]*", v):
            raise ValueError("api_key_env must be an environment variable NAME, e.g. OPENROUTER_API_KEY")
        return v


class ProviderService:
    def __init__(self, db: Database, settings: Settings):
        self.db = db
        self.settings = settings
        self._seed()

    def _seed(self) -> None:
        with self.db.connect() as conn:
            if conn.execute("SELECT COUNT(*) AS n FROM providers").fetchone()["n"]:
                return
            conn.execute(
                "INSERT INTO providers (id,name,kind,base_url,model,api_key_env,is_default,created_at)"
                " VALUES (?,?,?,?,?,?,1,?)",
                (new_id(), "Local model (vLLM)", "openai_compatible", self.settings.default_base_url,
                 self.settings.default_model, self.settings.default_api_key_env, now()),
            )

    def list(self) -> list[dict]:
        with self.db.connect() as conn:
            rows = conn.execute("SELECT * FROM providers ORDER BY created_at").fetchall()
        return [dict(r) | {"is_default": bool(r["is_default"])} for r in rows]

    def get(self, provider_id: str | None = None) -> dict:
        with self.db.connect() as conn:
            if provider_id:
                row = conn.execute("SELECT * FROM providers WHERE id=?", (provider_id,)).fetchone()
            else:
                row = conn.execute("SELECT * FROM providers ORDER BY is_default DESC, created_at LIMIT 1").fetchone()
        if row is None:
            raise KeyError(provider_id or "default")
        return dict(row)

    def _set_default(self, conn, provider_id: str) -> None:
        conn.execute("UPDATE providers SET is_default = CASE WHEN id=? THEN 1 ELSE 0 END", (provider_id,))

    def create(self, data: ProviderIn) -> dict:
        pid = new_id()
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO providers (id,name,kind,base_url,model,api_key_env,is_default,created_at)"
                " VALUES (?,?,?,?,?,?,0,?)",
                (pid, data.name, data.kind, data.base_url, data.model, data.api_key_env, now()),
            )
            if data.is_default:
                self._set_default(conn, pid)
        return self.get(pid)

    def update(self, provider_id: str, data: ProviderIn) -> dict:
        self.get(provider_id)
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE providers SET name=?, kind=?, base_url=?, model=?, api_key_env=? WHERE id=?",
                (data.name, data.kind, data.base_url, data.model, data.api_key_env, provider_id),
            )
            if data.is_default:
                self._set_default(conn, provider_id)
        return self.get(provider_id)

    def delete(self, provider_id: str) -> None:
        row = self.get(provider_id)
        with self.db.connect() as conn:
            if conn.execute("SELECT COUNT(*) AS n FROM providers").fetchone()["n"] <= 1:
                raise ValueError("cannot delete the last provider")
            conn.execute("DELETE FROM providers WHERE id=?", (provider_id,))
            if row["is_default"]:
                first = conn.execute("SELECT id FROM providers ORDER BY created_at LIMIT 1").fetchone()
                self._set_default(conn, first["id"])

    def instance(self, provider_id: str | None = None) -> tuple[dict, ModelProvider]:
        row = self.get(provider_id)
        return row, build_provider(row["kind"], row["base_url"], row["model"], row["api_key_env"],
                                   self.settings.request_timeout)
