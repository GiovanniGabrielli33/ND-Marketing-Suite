"""NVIDIA provider call: the reasoning switch is only sent when configured
(Nemotron 3.5 Super VL answers HTTP 500 to enable_thinking=false)."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest


def _response(text="Hola"):
    msg = SimpleNamespace(content=text)
    return SimpleNamespace(choices=[SimpleNamespace(message=msg, finish_reason="stop")])


@pytest.mark.asyncio
@pytest.mark.parametrize("setting, expected", [
    (None, None),
    (False, {"chat_template_kwargs": {"enable_thinking": False}}),
    (True, {"chat_template_kwargs": {"enable_thinking": True}}),
])
async def test_thinking_switch_only_sent_when_configured(app, setting, expected):
    from app.services import gemini_service as g
    create = AsyncMock(return_value=_response())
    with (
        patch.object(g.settings, "nvidia_enable_thinking", setting),
        patch.object(g._client.chat.completions, "create", create),
    ):
        assert await g._raw_completion([{"role": "user", "content": "x"}]) == "Hola"
    assert create.await_args.kwargs["extra_body"] == expected
    assert create.await_args.kwargs["model"] == g.settings.nvidia_default_model


@pytest.mark.parametrize("raw, expected", [("", None), ("  ", None), ("false", False), ("true", True)])
def test_enable_thinking_env_parsing(monkeypatch, raw, expected):
    from app.config import Settings
    monkeypatch.setenv("NVIDIA_ENABLE_THINKING", raw)
    assert Settings(_env_file=None).nvidia_enable_thinking is expected


def test_defaults_point_to_a_current_model(monkeypatch):
    from app.config import Settings
    for var in ("NVIDIA_DEFAULT_MODEL", "NVIDIA_MAX_TOKENS", "NVIDIA_ENABLE_THINKING",
                "NVIDIA_TIMEOUT_SECONDS", "NVIDIA_RETRIES"):
        monkeypatch.delenv(var, raising=False)
    s = Settings(_env_file=None)
    assert s.nvidia_default_model == "nvidia/nemotron-3.5-lightning-30b-a3b"
    assert s.nvidia_max_tokens == 16384 and s.nvidia_enable_thinking is False
    assert s.nvidia_timeout_seconds == 240 and s.nvidia_retries == 2


# ── Retries of one call on transient provider errors ─────────────────────────
def _req():
    import httpx
    return httpx.Request("POST", "https://integrate.api.nvidia.com/v1/chat/completions")


def _status_error(cls, code):
    import httpx
    return cls(f"HTTP {code}", response=httpx.Response(code, request=_req()), body=None)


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
        patch.object(g.settings, "nvidia_retries", 2),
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
        patch.object(g.settings, "nvidia_retries", 2),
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
