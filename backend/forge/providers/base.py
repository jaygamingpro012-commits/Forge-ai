"""Model-provider abstraction.

The rest of the platform only talks to `ModelProvider`. Swapping a self-hosted
vLLM server for llama.cpp, Ollama or an optional external API is a settings
change, not a code change.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Iterator


@dataclass(frozen=True)
class ChatMessage:
    role: str  # "system" | "user" | "assistant"
    content: str


class ProviderError(RuntimeError):
    """Raised when the model server is unreachable or returns an error."""


class ModelProvider(ABC):
    kind: str = "abstract"

    @abstractmethod
    def stream_chat(
        self,
        messages: list[ChatMessage],
        *,
        temperature: float = 0.2,
        max_tokens: int = 4096,
    ) -> Iterator[str]:
        """Yield text chunks of the model's reply as they arrive."""

    @abstractmethod
    def health(self) -> dict:
        """Return {"ok": bool, "detail": str, "models": [...]}; never raises."""
