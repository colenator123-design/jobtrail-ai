"""LLM client boundary. The rest of the app only sees `LLMClient.chat_json`,
so tests use a fake client and the provider can be swapped without touching
business logic."""

from __future__ import annotations

from typing import Any, Protocol

import httpx
from pydantic import BaseModel

from app.config import Settings, get_settings


def llm_schema(model: type[BaseModel]) -> dict[str, Any]:
    """JSON Schema for constrained decoding.

    Pydantic leaves fields with defaults out of "required", and with Ollama's
    structured outputs that lets a small model simply omit them (we measured
    F1 = 0 on the eval set because skills were never emitted). Every property is
    made required here; "no value" is expressed as null or [] instead.
    """

    def tighten(node: Any) -> Any:
        if isinstance(node, list):
            return [tighten(v) for v in node]
        if not isinstance(node, dict):
            return node
        result = {}
        for key, value in node.items():
            if key in {"default", "title"}:  # schema metadata, not field names
                continue
            if key in {"properties", "$defs"}:
                # keys here are field / model names: keep them, tighten their schemas
                result[key] = {name: tighten(sub) for name, sub in value.items()}
            else:
                result[key] = tighten(value)
        if result.get("type") == "object" and "properties" in result:
            result["required"] = list(result["properties"])
        return result

    return tighten(model.model_json_schema())


class LLMUnavailableError(RuntimeError):
    """The model could not be reached or returned an unusable HTTP response."""


class LLMClient(Protocol):
    name: str

    def chat_json(self, messages: list[dict[str, str]], schema: dict[str, Any]) -> str:
        """Return the raw text the model produced (expected to be JSON)."""
        ...


class OllamaClient:
    def __init__(self, base_url: str, model: str, timeout: float) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.name = f"ollama:{model}"

    def chat_json(self, messages: list[dict[str, str]], schema: dict[str, Any]) -> str:
        payload = {
            "model": self.model,
            "messages": messages,
            # Ollama constrains decoding to this JSON Schema (structured outputs).
            "format": schema,
            "stream": False,
            "think": False,
            "options": {"temperature": 0, "num_predict": 800},
        }
        try:
            response = httpx.post(f"{self.base_url}/api/chat", json=payload, timeout=self.timeout)
            response.raise_for_status()
            return response.json()["message"]["content"]
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
            raise LLMUnavailableError(f"{type(exc).__name__}: {exc}") from exc


def get_llm_client(settings: Settings | None = None) -> LLMClient | None:
    """None means "rules only": the app still works without any model."""
    settings = settings or get_settings()
    if settings.llm_provider == "rules":
        return None
    return OllamaClient(settings.ollama_url, settings.ollama_model, settings.llm_timeout_seconds)
