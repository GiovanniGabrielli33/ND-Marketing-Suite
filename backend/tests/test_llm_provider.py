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
    for var in ("NVIDIA_DEFAULT_MODEL", "NVIDIA_MAX_TOKENS", "NVIDIA_ENABLE_THINKING"):
        monkeypatch.delenv(var, raising=False)
    s = Settings(_env_file=None)
    assert s.nvidia_default_model == "nvidia/nemotron-3.5-super-vl-120b-a12b"
    assert s.nvidia_max_tokens == 16384 and s.nvidia_enable_thinking is None
