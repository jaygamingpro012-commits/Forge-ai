"""Provider for any server that speaks the OpenAI chat-completions protocol.

Covers vLLM (`vllm serve`), SGLang, llama.cpp's `llama-server`, Ollama
(`/v1`), LM Studio, and hosted APIs such as OpenRouter or DeepInfra.
"""
from __future__ import annotations

import json
import os
from typing import Iterator

import requests

from .base import ChatMessage, ModelProvider, ProviderError


class OpenAICompatibleProvider(ModelProvider):
    kind = "openai_compatible"

    def __init__(self, base_url: str, model: str, api_key_env: str = "", timeout: float = 600.0):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key_env = api_key_env
        self.timeout = timeout

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        key = os.environ.get(self.api_key_env, "") if self.api_key_env else ""
        if key:
            headers["Authorization"] = f"Bearer {key}"
        return headers

    def stream_chat(
        self,
        messages: list[ChatMessage],
        *,
        temperature: float = 0.2,
        max_tokens: int = 4096,
    ) -> Iterator[str]:
        payload = {
            "model": self.model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
        }
        try:
            resp = requests.post(
                f"{self.base_url}/chat/completions",
                headers=self._headers(),
                data=json.dumps(payload),
                stream=True,
                timeout=(10, self.timeout),
            )
        except requests.RequestException as exc:
            raise ProviderError(f"Cannot reach model server at {self.base_url}: {exc}") from exc

        with resp:
            if resp.status_code != 200:
                body = resp.text[:500]
                raise ProviderError(f"Model server returned HTTP {resp.status_code}: {body}")
            for raw in resp.iter_lines(decode_unicode=True):
                if not raw or not raw.startswith("data:"):
                    continue
                data = raw[5:].strip()
                if data == "[DONE]":
                    return
                try:
                    event = json.loads(data)
                except json.JSONDecodeError:
                    continue
                if "error" in event:
                    raise ProviderError(str(event["error"]))
                for choice in event.get("choices", []):
                    text = (choice.get("delta") or {}).get("content")
                    if text:
                        yield text

    def health(self) -> dict:
        try:
            resp = requests.get(f"{self.base_url}/models", headers=self._headers(), timeout=5)
        except requests.RequestException as exc:
            return {"ok": False, "detail": f"Unreachable: {exc.__class__.__name__}", "models": []}
        if resp.status_code != 200:
            return {"ok": False, "detail": f"HTTP {resp.status_code}", "models": []}
        try:
            models = [m.get("id", "") for m in resp.json().get("data", [])]
        except ValueError:
            models = []
        found = self.model in models if models else True
        detail = "Connected" if found else f"Connected, but model '{self.model}' is not loaded"
        return {"ok": found, "detail": detail, "models": models}
