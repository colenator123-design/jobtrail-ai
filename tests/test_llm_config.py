import httpx
import pytest

from app import llm
from app.config import get_settings
from app.llm import LLMUnavailableError, OllamaClient, get_llm_client


def test_ollama_client_sends_schema_and_reads_content(monkeypatch):
    captured = {}

    def fake_post(url, json, timeout):
        captured.update(url=url, payload=json, timeout=timeout)
        return httpx.Response(
            200, json={"message": {"content": '{"ok": true}'}}, request=httpx.Request("POST", url)
        )

    monkeypatch.setattr(llm.httpx, "post", fake_post)
    client = OllamaClient("http://ollama:11434/", "qwen3:1.7b", timeout=5)

    assert (
        client.chat_json([{"role": "user", "content": "hi"}], {"type": "object"}) == '{"ok": true}'
    )
    assert captured["url"] == "http://ollama:11434/api/chat"
    assert captured["payload"]["format"] == {"type": "object"}
    assert captured["payload"]["options"]["temperature"] == 0
    assert client.name == "ollama:qwen3:1.7b"


@pytest.mark.parametrize(
    "response",
    [
        httpx.ConnectError("refused"),
        httpx.Response(500, request=httpx.Request("POST", "http://x")),
        httpx.Response(200, json={"unexpected": 1}, request=httpx.Request("POST", "http://x")),
    ],
)
def test_ollama_failures_become_llm_unavailable(monkeypatch, response):
    def fake_post(*_, **__):
        if isinstance(response, Exception):
            raise response
        return response

    monkeypatch.setattr(llm.httpx, "post", fake_post)
    with pytest.raises(LLMUnavailableError):
        OllamaClient("http://x", "m", 1).chat_json([], {})


def test_provider_selection(monkeypatch):
    monkeypatch.setenv("JOBTRAIL_LLM_PROVIDER", "rules")
    assert get_llm_client() is None
    monkeypatch.setenv("JOBTRAIL_LLM_PROVIDER", "ollama")
    assert isinstance(get_llm_client(), OllamaClient)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("JOBTRAIL_LLM_PROVIDER", "openai"),
        ("JOBTRAIL_JD_TOKEN_BUDGET", "abc"),
        ("JOBTRAIL_JD_TOKEN_BUDGET", "10"),
    ],
)
def test_invalid_settings_fail_fast(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError):
        get_settings()
