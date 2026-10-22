"""LLM provider selection (LLM_PROVIDER=gemini | nvidia) and the provider call:
body extras per provider, defaults, env parsing and retries on transient errors."""
from __future__ import annotations

import dataclasses
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

PROVIDER_VARS = ("LLM_PROVIDER", "GEMINI_API_KEY", "GEMINI_DEFAULT_MODEL", "GEMINI_MAX_TOKENS",
                 "GEMINI_REASONING_EFFORT", "NVIDIA_DEFAULT_MODEL", "NVIDIA_MAX_TOKENS",
                 "NVIDIA_ENABLE_THINKING", "NVIDIA_TIMEOUT_SECONDS", "NVIDIA_RETRIES")


@pytest.fixture
def clean_env(monkeypatch):
    for var in PROVIDER_VARS:
        monkeypatch.delenv(var, raising=False)
    return monkeypatch


def _settings(**env):
    from app.config import Settings
    return Settings(_env_file=None, **env)


def _response(text="Hola"):
    msg = SimpleNamespace(content=text)
    return SimpleNamespace(choices=[SimpleNamespace(message=msg, finish_reason="stop")])


# ── Provider selection ────────────────────────────────────────────────────────
def test_gemini_is_the_default_provider(app, clean_env):
    from app.services.gemini_service import active_llm
    llm = active_llm(_settings(gemini_api_key="k-gemini"))
    assert llm.provider == "gemini"
    assert llm.base_url == "https://generativelanguage.googleapis.com/v1beta/openai/"
    assert llm.model == "gemini-3.8-flash" and llm.max_tokens == 16384
    assert llm.api_key == "k-gemini" and llm.extra_body is None


def test_gemini_reasoning_effort_is_sent_only_when_set(app, clean_env):
    from app.services.gemini_service import active_llm
    llm = active_llm(_settings(gemini_api_key="k", gemini_reasoning_effort="low"))
    assert llm.extra_body == {"reasoning_effort": "low"}


def test_gemini_without_key_falls_back_to_nvidia(app, clean_env):
    from app.services.gemini_service import active_llm
    llm = active_llm(_settings(llm_provider="gemini", gemini_api_key="", nvidia_api_key="k-nv"))
    assert llm.provider == "nvidia" and llm.api_key == "k-nv"


@pytest.mark.parametrize("setting, expected", [
    (None, None),
    (False, {"chat_template_kwargs": {"enable_thinking": False}}),
    (True, {"chat_template_kwargs": {"enable_thinking": True}}),
])
def test_nvidia_thinking_switch_only_sent_when_configured(app, clean_env, setting, expected):
    from app.services.gemini_service import active_llm
    llm = active_llm(_settings(llm_provider="nvidia", nvidia_enable_thinking=setting))
    assert llm.provider == "nvidia" and llm.extra_body == expected
    assert llm.model == "nvidia/nemotron-3.5-lightning-30b-a3b"


@pytest.mark.parametrize("raw, expected", [("", None), ("  ", None), ("false", False), ("true", True)])
def test_enable_thinking_env_parsing(clean_env, raw, expected):
    clean_env.setenv("NVIDIA_ENABLE_THINKING", raw)
    assert _settings().nvidia_enable_thinking is expected


@pytest.mark.parametrize("raw, expected", [("NVIDIA", "nvidia"), (" Gemini ", "gemini")])
def test_provider_env_is_case_insensitive(clean_env, raw, expected):
    clean_env.setenv("LLM_PROVIDER", raw)
    assert _settings().llm_provider == expected


def test_unknown_provider_is_rejected(clean_env):
    from pydantic import ValidationError
    clean_env.setenv("LLM_PROVIDER", "deepseek")
    with pytest.raises(ValidationError):
        _settings()


def test_defaults(clean_env):
    s = _settings()
    assert s.llm_provider == "gemini" and s.gemini_reasoning_effort is None
    assert s.nvidia_max_tokens == 16384 and s.nvidia_enable_thinking is False
    assert s.nvidia_timeout_seconds == 240 and s.nvidia_retries == 2
    assert s.gemini_timeout_seconds == 240 and s.gemini_retries == 2


# ── The call itself ───────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_call_uses_active_provider_settings(app):
    from app.services import gemini_service as g
    llm = g.LLMConfig("gemini", "k", "https://x/", "gemini-3.8-flash", 16384, 0.7, 0.95, 240, 2,
                      {"reasoning_effort": "low"})
    create = AsyncMock(return_value=_response())
    with patch.object(g, "_LLM", llm), patch.object(g._client.chat.completions, "create", create):
        assert await g._raw_completion([{"role": "user", "content": "x"}]) == "Hola"
    kw = create.await_args.kwargs
    assert kw["model"] == "gemini-3.8-flash" and kw["max_tokens"] == 16384
    assert kw["extra_body"] == {"reasoning_effort": "low"}


# ── Retries of one call on transient provider errors ─────────────────────────
def _req():
    import httpx
    return httpx.Request("POST", "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions")


def _status_error(cls, code):
    import httpx
    return cls(f"HTTP {code}", response=httpx.Response(code, request=_req()), body=None)


def _with_retries(g, n):
    return patch.object(g, "_LLM", dataclasses.replace(g._LLM, retries=n))


@pytest.mark.asyncio
@pytest.mark.parametrize("make_error", [
    lambda: __import__("openai").APITimeoutError(request=_req()),
    lambda: _status_error(__import__("openai").InternalServerError, 500),
    lambda: _status_error(__import__("openai").RateLimitError, 429),
])
async def test_transient_error_is_retried_then_succeeds(app, make_error):
    from app.services import gemini_service as g
    create = AsyncMock(side_effect=[make_error(), _response("Listo")])
    sleep = AsyncMock()
    with (
        patch.object(g._client.chat.completions, "create", create),
        patch.object(g.asyncio, "sleep", sleep),
        _with_retries(g, 2),
    ):
        assert await g._raw_completion([{"role": "user", "content": "x"}]) == "Listo"
    assert create.await_count == 2 and sleep.await_args.args[0] == 3


@pytest.mark.asyncio
async def test_gives_up_after_configured_retries(app):
    import openai
    from app.services import gemini_service as g
    create = AsyncMock(side_effect=[_status_error(openai.InternalServerError, 500)] * 3)
    sleep = AsyncMock()
    with (
        patch.object(g._client.chat.completions, "create", create),
        patch.object(g.asyncio, "sleep", sleep),
        _with_retries(g, 2),
        pytest.raises(openai.InternalServerError),
    ):
        await g._raw_completion([{"role": "user", "content": "x"}])
    assert create.await_count == 3
    assert [c.args[0] for c in sleep.await_args_list] == [3, 10]


@pytest.mark.asyncio
async def test_non_transient_error_is_not_retried(app):
    import openai
    from app.services import gemini_service as g
    create = AsyncMock(side_effect=_status_error(openai.NotFoundError, 404))   # retired model
    with (
        patch.object(g._client.chat.completions, "create", create),
        patch.object(g.asyncio, "sleep", AsyncMock()),
        pytest.raises(openai.NotFoundError),
    ):
        await g._raw_completion([{"role": "user", "content": "x"}])
    assert create.await_count == 1
