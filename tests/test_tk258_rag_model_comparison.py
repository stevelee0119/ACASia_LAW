"""TK-258: RAG 대조(drive/claim) 단계의 모델 비교 측정 설정(합성 입력, 법률 판단 품질은 재지 않는다).

- 미설정이면 요청·공급자 선택이 지금과 같다.
- 설정하면 RAG 단계에만 공급자·모델·사고 수준·출력 상한·대기 상한·공통 지시문이 적용된다.
"""
from __future__ import annotations

import asyncio
import json
from dataclasses import replace

import httpx
import pytest

from packages.common import config
from packages.common.config import ProviderConfig, Settings
from packages.common.enums import LLMRole
from packages.llm_router.providers import (AnthropicProvider, GeminiProvider, LLMRequest, OpenAIProvider,
                                           _gemini_thinking_config, rag_timeout)
from packages.llm_router.routing import rag_provider_override
from packages.rag_engine.review import KOREAN_RAG_REVIEW_SYSTEM_PROMPT, RAG_REVIEW_SYSTEM_PROMPT
from packages.rag_engine.review_profile import select_review_profile, with_review_context
from packages.rag_engine.review import review_document

from korean_law_profile.test_review_path import (PREMISES, inputs, isolated_settings,  # noqa: F401
                                                 make_router, pii_engine, request_for)

_REAL_CLIENT = httpx.AsyncClient
ENV = ("LV_RAG_PROVIDER", "LV_RAG_MODEL", "LV_RAG_EFFORT", "LV_RAG_ANTHROPIC_THINKING",
       "LV_RAG_UNIFORM_PROFILE", "LV_RAG_MAX_TOKENS", "LV_RAG_LLM_TIMEOUT_SECONDS")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ENV:
        monkeypatch.delenv(name, raising=False)


def _send(cls, model, settings, request, monkeypatch, status=200, message="synthetic rejection of effort"):
    monkeypatch.setenv("TK258_KEY", "synthetic")
    sent = []

    def handler(req: httpx.Request):
        sent.append(json.loads(req.content))
        if status != 200:
            return httpx.Response(status, json={"error": {"message": message}})
        if cls is AnthropicProvider:
            body = {"content": [{"type": "text", "text": "{}"}], "stop_reason": "end_turn",
                    "usage": {"input_tokens": 10, "output_tokens": 2}}
        elif cls is GeminiProvider:
            body = {"candidates": [{"content": {"parts": [{"text": "{}"}]}, "finishReason": "STOP"}],
                    "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 2}}
        else:
            body = {"choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 2}}
        return httpx.Response(200, json=body)

    def client(*a, **k):
        k["transport"] = httpx.MockTransport(handler)
        return _REAL_CLIENT(*a, **k)
    monkeypatch.setattr(httpx, "AsyncClient", client)
    provider = cls(ProviderConfig(name=cls.name, enabled=True, api_key_env="TK258_KEY", model=model,
                                  base_url="https://api.synthetic.test/v1"))
    provider.settings = settings
    return sent, asyncio.run(provider.generate(request))


def _req(stage="drive_rag_advisory"):
    return LLMRequest("지시문", "입력", max_tokens=4000, metadata={"stage": stage} if stage else {})


def _settings(tmp_path, **kw):
    return Settings(storage_root=tmp_path, allow_network=True, **kw)


@pytest.mark.parametrize("stage", ["drive_rag_advisory", "claim_rag_advisory"])
def test_tk258_anthropic_rag_stage_carries_effort_and_thinking(tmp_path, monkeypatch, stage):
    s = _settings(tmp_path, rag_effort="medium", rag_anthropic_thinking="adaptive")
    sent, resp = _send(AnthropicProvider, "claude-haiku-5-5", s, _req(stage), monkeypatch)
    assert resp.ok and sent[-1]["output_config"] == {"effort": "medium"}
    assert sent[-1]["thinking"] == {"type": "adaptive"}


@pytest.mark.parametrize("stage", ["whole_doc_select", "claim_search", ""])
def test_tk258_non_rag_stages_unchanged(tmp_path, monkeypatch, stage):
    s = _settings(tmp_path, rag_effort="medium", rag_anthropic_thinking="adaptive")
    sent, _ = _send(AnthropicProvider, "claude-sonnet-5-5", s, _req(stage), monkeypatch)
    assert "output_config" not in sent[-1] and "thinking" not in sent[-1]
    sent, _ = _send(OpenAIProvider, "gpt-6.2-sol", s, _req(stage), monkeypatch)
    assert "reasoning_effort" not in sent[-1]


def test_tk258_unset_keeps_request_bodies(tmp_path, monkeypatch):
    s = _settings(tmp_path)
    sent, _ = _send(AnthropicProvider, "claude-sonnet-5-5", s, _req(), monkeypatch)
    assert set(sent[-1]) == {"model", "max_tokens", "system", "messages", "temperature"}
    sent, _ = _send(OpenAIProvider, "gpt-6.2-sol", s, _req(), monkeypatch)
    assert "reasoning_effort" not in sent[-1]


@pytest.mark.parametrize("effort,expected", [("medium", "medium"), ("low", "low"), ("max", "xhigh")])
def test_tk258_openai_reasoning_effort_on_rag_only(tmp_path, monkeypatch, effort, expected):
    sent, resp = _send(OpenAIProvider, "gpt-6.2-sol", _settings(tmp_path, rag_effort=effort), _req(), monkeypatch)
    assert resp.ok and sent[-1]["reasoning_effort"] == expected


def test_tk258_gemini_thinking_level_follows_effort(tmp_path):
    s = _settings(tmp_path, rag_effort="medium")
    provider = GeminiProvider(ProviderConfig(name="gemini", enabled=True, api_key_env="X", model="gemini-4-hydrogen"))
    _, request = rag_provider_override(provider, _req(), s)
    assert request.metadata["thinking_level"] == "MEDIUM"
    assert _gemini_thinking_config("gemini-4-hydrogen", replace(request, schema={"type": "object"}), set()) == {
        "thinkingLevel": "MEDIUM"}
    # 설정이 없으면 지금처럼 메타데이터를 건드리지 않는다.
    _, untouched = rag_provider_override(provider, _req(), _settings(tmp_path))
    assert "thinking_level" not in untouched.metadata


def test_tk258_model_override_only_for_preferred_provider(tmp_path):
    s = _settings(tmp_path, rag_provider="anthropic", rag_model="claude-haiku-5-5")
    anthropic = AnthropicProvider(ProviderConfig(name="anthropic", enabled=True, api_key_env="X", model="claude-sonnet-5-5"))
    openai = OpenAIProvider(ProviderConfig(name="openai", enabled=True, api_key_env="X", model="gpt-6.2-sol"))
    chosen, _ = rag_provider_override(anthropic, _req(), s)
    assert chosen.config.model == "claude-haiku-5-5" and anthropic.config.model == "claude-sonnet-5-5"
    fallback, _ = rag_provider_override(openai, _req(), s)
    assert fallback is openai


def test_tk258_pick_prefers_rag_provider_then_keeps_order(tmp_path):
    router, _ = make_router(False, ("anthropic", "openai", "gemini"))
    assert router.pick(LLMRole.PRIMARY_REASONER).name == "anthropic"
    assert router.pick(LLMRole.PRIMARY_REASONER, prefer="gemini").name == "gemini"
    assert router.pick(LLMRole.PRIMARY_REASONER, prefer="gemini", exclude=["gemini"]).name == "anthropic"


@pytest.mark.parametrize("name", ["openai", "gemini"])
def test_tk258_uniform_profile_applies_korean_prompt_to_any_provider(name):
    marked = with_review_context(request_for(), enabled=True, reference_date="2024-05-04")
    off = select_review_profile(marked, provider_name=name, role=LLMRole.PRIMARY_REASONER, enabled=True)
    assert off.system == RAG_REVIEW_SYSTEM_PROMPT
    on = select_review_profile(marked, provider_name=name, role=LLMRole.PRIMARY_REASONER, enabled=True,
                               any_provider=True)
    assert on.system == KOREAN_RAG_REVIEW_SYSTEM_PROMPT


@pytest.mark.parametrize("name", ["anthropic", "openai", "gemini"])
def test_tk258_real_router_path_uses_preferred_provider_profile_and_max_tokens(monkeypatch, name):
    for key, value in (("LV_KOREAN_LAW_REVIEW_PROFILE", "1"), ("LV_RAG_PROVIDER", name),
                       ("LV_RAG_UNIFORM_PROFILE", "1"), ("LV_RAG_MAX_TOKENS", "16000")):
        monkeypatch.setenv(key, value)
    router, providers = make_router(True, ("anthropic", "openai", "gemini"))
    router.settings = Settings(korean_law_review_profile=True)
    config._settings = router.settings
    router.limits["max_output_tokens"] = 16000
    result, library, context = inputs(PREMISES[0])
    review_document(result, library, router, context, pii_engine())
    requests = providers[name].requests
    assert len(requests) == 2 and all(not providers[n].requests for n in providers if n != name)
    for request in requests:
        assert request.system.endswith(KOREAN_RAG_REVIEW_SYSTEM_PROMPT)
        assert request.max_tokens == 16000


def test_tk258_env_values_validated(tmp_path, monkeypatch):
    for key, value in (("LV_RAG_PROVIDER", " OpenAI "), ("LV_RAG_EFFORT", "MEDIUM"),
                       ("LV_RAG_ANTHROPIC_THINKING", "Adaptive"), ("LV_RAG_MAX_TOKENS", "999999"),
                       ("LV_RAG_LLM_TIMEOUT_SECONDS", "600"), ("LV_RAG_UNIFORM_PROFILE", "1"),
                       ("LV_RAG_MODEL", " gpt-6-luna ")):
        monkeypatch.setenv(key, value)
    s = Settings(storage_root=tmp_path)
    assert (s.rag_provider, s.rag_effort, s.rag_anthropic_thinking, s.rag_max_tokens, s.rag_llm_timeout_seconds,
            s.rag_uniform_profile, s.rag_model) == ("openai", "medium", "adaptive", 64000, 600.0, True, "gpt-6-luna")
    monkeypatch.setenv("LV_RAG_PROVIDER", "mistral")
    monkeypatch.setenv("LV_RAG_EFFORT", "lowest")
    s = Settings(storage_root=tmp_path)
    assert (s.rag_provider, s.rag_effort) == ("", "")


def test_tk258_defaults_and_config_version(tmp_path, monkeypatch):
    base = Settings(storage_root=tmp_path)
    assert (base.rag_max_tokens, base.rag_llm_timeout_seconds, base.rag_uniform_profile) == (4000, 0.0, False)
    monkeypatch.setenv("LV_RAG_EFFORT", "medium")
    assert Settings(storage_root=tmp_path).model_config_version() != base.model_config_version()


def test_tk258_rag_timeout_only_for_rag_stages(tmp_path):
    s = _settings(tmp_path, rag_llm_timeout_seconds=600.0)
    assert rag_timeout(s, _req()) == 600.0 and rag_timeout(s, _req("claim_search")) == 0.0
    provider = AnthropicProvider(ProviderConfig(name="anthropic", enabled=True, api_key_env="X", model="m"))
    provider.settings = s
    assert provider._timeout(_req()) == 600.0 and provider._timeout(_req("x")) == s.http_timeout * 3


def test_tk258_provider_rejection_is_not_silently_dropped(tmp_path, monkeypatch):
    s = _settings(tmp_path, rag_anthropic_thinking="disabled")
    sent, resp = _send(AnthropicProvider, "claude-sonnet-5-5", s, _req(), monkeypatch, status=400)
    assert not resp.ok and resp.error.startswith("HTTP 400")
    assert all(body.get("thinking") == {"type": "disabled"} for body in sent)


@pytest.mark.parametrize("comparison,calls", [(True, 1), (False, 2)])
def test_tk258_gemini_thinking_rejection_not_dropped_in_comparison(tmp_path, monkeypatch, comparison, calls):
    # 비교 측정이면 사고 수준을 뺀 재전송 없이 실패로 남고, 아니면 지금처럼 빼고 다시 보낸다.
    monkeypatch.setattr(GeminiProvider, "_quirks", {"gemini-4-hydrogen": {"no_thinking_level"}} if comparison else {})
    s = _settings(tmp_path, rag_effort="medium" if comparison else "")
    req = replace(_req(), metadata={"stage": "drive_rag_advisory", "thinking_level": "MEDIUM"})
    sent, resp = _send(GeminiProvider, "gemini-4-hydrogen", s, req, monkeypatch, status=400,
                       message="thinking level is not supported")
    assert len(sent) == calls and not resp.ok
    assert all(body["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "MEDIUM"} for body in sent[:1])
    if not comparison:
        assert "thinkingConfig" not in sent[1]["generationConfig"]


@pytest.mark.parametrize("comparison", [True, False])
def test_tk258_max_tokens_recovery_keeps_effort_and_cap_in_comparison(monkeypatch, comparison):
    router, providers = make_router(False, ("gemini",))
    router.settings = replace(router.settings, rag_effort="medium" if comparison else "", rag_max_tokens=4000)
    router.limits["max_output_tokens"] = 16000
    gemini = providers["gemini"]
    gemini.plan = ["EMPTY_RESPONSE: 본문 없는 응답(finishReason=MAX_TOKENS, thinking 4000 tokens, 한도 4000)"]
    asyncio.run(router.run(LLMRole.PRIMARY_REASONER, request_for()))
    levels = [r.metadata.get("thinking_level") for r in gemini.requests]
    if comparison:
        assert levels[0] == "MEDIUM" and all(level == "MEDIUM" for level in levels)
        assert all(r.max_tokens <= 4000 for r in gemini.requests)
    else:
        assert len(gemini.requests) == 2 and levels[1] == "LOW" and gemini.requests[1].max_tokens > 4000


def test_tk258_override_copy_reused_between_calls(tmp_path):
    s = _settings(tmp_path, rag_provider="anthropic", rag_model="claude-haiku-5-5")
    anthropic = AnthropicProvider(ProviderConfig(name="anthropic", enabled=True, api_key_env="X", model="claude-sonnet-5-5"))
    first, _ = rag_provider_override(anthropic, _req(), s)
    first._omit_temperature = True
    second, _ = rag_provider_override(anthropic, _req(), s)
    assert second is first and second._omit_temperature


def test_tk258_rag_settings_in_execution_snapshot(tmp_path, monkeypatch):
    from apps.api import job_control
    s = _settings(tmp_path, rag_provider="openai", rag_effort="medium", rag_max_tokens=32000)
    monkeypatch.setattr(job_control, "get_settings", lambda: s)
    saved = job_control.execution_settings_snapshot()["settings"]
    for name in ("rag_provider", "rag_model", "rag_effort", "rag_anthropic_thinking", "rag_uniform_profile",
                 "rag_max_tokens", "rag_llm_timeout_seconds"):
        assert saved[name] == getattr(s, name)


def test_tk258_unlimited_output_omits_or_maximizes_limit(tmp_path, monkeypatch):
    # 2026-12-12 사용자 지시: 측정 중 출력 한도 미적용.
    s = _settings(tmp_path, rag_effort="medium", rag_unlimited_output=True)
    assert s.rag_output_tokens() == 128000
    req = replace(_req(), max_tokens=s.rag_output_tokens())
    sent, _ = _send(OpenAIProvider, "gpt-6.2-sol", s, req, monkeypatch)
    assert "max_tokens" not in sent[-1] and "max_completion_tokens" not in sent[-1]
    monkeypatch.setattr(GeminiProvider, "_quirks", {})
    sent, _ = _send(GeminiProvider, "gemini-4-hydrogen", s, req, monkeypatch)
    assert "maxOutputTokens" not in sent[-1]["generationConfig"]
    sent, _ = _send(AnthropicProvider, "claude-haiku-5-5", s, req, monkeypatch)
    assert sent[-1]["max_tokens"] == 128000
    # RAG 아닌 단계는 그대로 한도를 보낸다.
    sent, _ = _send(OpenAIProvider, "gpt-6.2-sol", s, _req("claim_search"), monkeypatch)
    assert sent[-1]["max_tokens"] == 4000
    assert _settings(tmp_path).rag_output_tokens() == 4000


def test_tk258_unlimited_output_env_and_review_path(monkeypatch):
    for key, value in (("LV_RAG_PROVIDER", "openai"), ("LV_RAG_EFFORT", "medium"), ("LV_RAG_UNLIMITED_OUTPUT", "1")):
        monkeypatch.setenv(key, value)
    router, providers = make_router(False, ("openai",))
    router.settings = Settings()
    config._settings = router.settings
    router.limits["max_output_tokens"] = 128000
    assert router.settings.rag_unlimited_output
    result, library, context = inputs(PREMISES[0])
    review_document(result, library, router, context, pii_engine())
    assert providers["openai"].requests and all(r.max_tokens == 128000 for r in providers["openai"].requests)
