"""No key, local Ollama with a vision model: answers come from that model.

Every test talks to a fake Ollama. conftest turns the fallback off so a
developer's real server cannot decide which model a test uses; these tests
turn it back on deliberately.
"""
from __future__ import annotations

from typing import Any

import httpx
import pytest

from watch_skill.config import reset_settings
from watch_skill.vision import resolve


class _FakeOllama:
    """/api/tags and /api/show for a chosen set of models."""

    def __init__(self, models: dict[str, list[str] | None], up: bool = True) -> None:
        self.models = models  # name -> capabilities (None: server predates them)
        self.up = up
        self.calls: list[str] = []

    def get(self, url: str, timeout: float = 0) -> httpx.Response:
        self.calls.append(url)
        if not self.up:
            raise httpx.ConnectError("refused")
        body = {"models": [{"name": name} for name in self.models]}
        return httpx.Response(200, json=body, request=httpx.Request("GET", url))

    def post(self, url: str, json: dict[str, Any], timeout: float = 0) -> httpx.Response:
        self.calls.append(url)
        caps = self.models[json["model"]]
        body: dict[str, Any] = {"details": {}}
        if caps is not None:
            body["capabilities"] = caps
        return httpx.Response(200, json=body, request=httpx.Request("POST", url))


@pytest.fixture()
def ollama(monkeypatch: pytest.MonkeyPatch):
    def install(models: dict[str, list[str] | None], up: bool = True) -> _FakeOllama:
        fake = _FakeOllama(models, up)
        monkeypatch.setattr(resolve.httpx, "get", fake.get)
        monkeypatch.setattr(resolve.httpx, "post", fake.post)
        return fake

    monkeypatch.setenv("WATCHSKILL_VISION_LOCAL_FALLBACK", "true")
    reset_settings()
    resolve.forget_local_vision()
    yield install
    resolve.forget_local_vision()


def test_no_key_picks_the_best_local_vision_model(ollama) -> None:
    ollama({
        "gemma3:1b": ["completion"],
        "qwen2.5vl:3b": ["completion", "vision"],
        "llava:7b": ["completion", "vision"],
        "nomic-embed-text": ["embedding"],
    })
    resolved = resolve.resolve_tier("strong")
    assert resolved == resolve.ResolvedVision("ollama", "qwen2.5vl:3b", True)


def test_a_text_only_model_is_never_chosen(ollama) -> None:
    ollama({"gemma3:1b": ["completion"], "llama3.2:3b": ["completion"]})
    resolved = resolve.resolve_tier("strong")
    assert resolved.provider == "anthropic" and not resolved.local_fallback


def test_an_unlisted_model_that_reports_vision_is_used(ollama) -> None:
    ollama({"someone/new-vlm:4b": ["completion", "vision"]})
    assert resolve.resolve_tier("cheap").model == "someone/new-vlm:4b"


def test_a_server_without_capabilities_is_trusted_by_family_only(ollama) -> None:
    ollama({"phi3:mini": None, "llava:7b": None})
    assert resolve.resolve_tier("strong").model == "llava:7b"


def test_a_configured_key_wins_without_probing(ollama, monkeypatch) -> None:
    fake = ollama({"qwen2.5vl:3b": ["vision"]})
    monkeypatch.setenv("WATCHSKILL_ANTHROPIC_API_KEY", "sk-test")
    reset_settings()
    assert resolve.resolve_tier("strong").provider == "anthropic"
    assert fake.calls == []


def test_the_setting_turns_it_off(ollama, monkeypatch) -> None:
    fake = ollama({"qwen2.5vl:3b": ["vision"]})
    monkeypatch.setenv("WATCHSKILL_VISION_LOCAL_FALLBACK", "false")
    reset_settings()
    assert resolve.resolve_tier("strong").provider == "anthropic"
    assert fake.calls == []


def test_a_policy_without_local_models_is_asked_first(ollama) -> None:
    from watch_skill.policy import ExecutionPolicy, use_policy

    fake = ollama({"qwen2.5vl:3b": ["vision"]})
    with use_policy(ExecutionPolicy(allow_local_models=False)):
        assert resolve.resolve_tier("strong").provider == "anthropic"
    assert fake.calls == []


def test_a_server_that_is_down_leaves_the_configured_provider(ollama) -> None:
    ollama({}, up=False)
    assert resolve.resolve_tier("strong").provider == "anthropic"


def test_the_probe_is_cached(ollama) -> None:
    fake = ollama({"qwen2.5vl:3b": ["vision"]})
    resolve.resolve_tier("strong")
    first = len(fake.calls)
    resolve.resolve_tier("cheap")
    assert len(fake.calls) == first


def test_get_vision_falls_back_unless_the_model_is_named(ollama) -> None:
    from watch_skill.vision import get_vision

    ollama({"qwen2.5vl:3b": ["vision"]})
    assert get_vision("strong").client.provider == "ollama"
    explicit = get_vision("strong", provider="openai", model="gpt-x")
    assert (explicit.client.provider, explicit.client.model) == ("openai", "gpt-x")


def test_the_answer_verify_pass_uses_the_local_model(ollama, monkeypatch) -> None:
    from watch_skill.answer import engine
    from watch_skill.vision.client import VisionClient

    ollama({"qwen2.5vl:3b": ["vision"]})
    used: list[tuple[str, str]] = []

    def fake_generate(self, prompt, images=None, timeout=None) -> str:
        used.append((self.provider, self.model))
        return '{"supported": true, "certainty": 0.9, "answer": "a red square at 00:04"}'

    monkeypatch.setattr(VisionClient, "generate", fake_generate)
    result = engine._try_model_verify("what is shown?", [], [], "", "strong")
    assert result == (True, 0.9, "a red square at 00:04")
    assert used == [("ollama", "qwen2.5vl:3b")]


def test_offline_only_cost_policy_counts_the_local_fallback(ollama, monkeypatch) -> None:
    from watch_skill.answer import engine
    from watch_skill.config import get_settings

    ollama({"qwen2.5vl:3b": ["vision"]})
    monkeypatch.setenv("WATCHSKILL_COST_POLICY", "offline_only")
    reset_settings()
    assert engine._tiers_for_policy(get_settings(), 0.2, 0.6) == ["cheap", "strong"]


def test_the_plan_names_the_model_that_will_answer(ollama) -> None:
    ollama({"qwen2.5vl:3b": ["vision"]})
    plan = resolve.plan_for_tier("strong")
    assert plan["local_fallback"] is True
    assert "ollama" in str(plan) and "qwen2.5vl:3b" in str(plan)


def test_doctor_says_which_model_answers(ollama, monkeypatch) -> None:
    from watch_skill.health.doctor import check_answer_model

    ollama({"qwen2.5vl:3b": ["vision"]})
    assert "qwen2.5vl:3b from the local Ollama" in check_answer_model().message

    resolve.forget_local_vision()
    ollama({}, up=False)
    none = check_answer_model()
    assert none.status == "ok" and "ollama pull" in none.message

    monkeypatch.setenv("WATCHSKILL_ANTHROPIC_API_KEY", "sk-test")
    reset_settings()
    assert "anthropic:" in check_answer_model().message


def test_index_time_descriptions_stay_on_the_configured_provider(ollama, monkeypatch) -> None:
    """The fallback is for answers. Describing every scene of every watch on a
    CPU model would make each watch minutes slower, unasked."""
    from watch_skill.index import store

    ollama({"qwen2.5vl:3b": ["vision"]})
    asked: list[dict[str, Any]] = []

    def fake_get_vision(tier, provider=None, model=None, phase="vision"):
        asked.append({"provider": provider, "model": model, "phase": phase})
        raise RuntimeError("stop here")

    class _Conn:
        def execute(self, *args):
            return self

        def fetchall(self):
            return [{"id": 1, "frame_path": __file__}]

    monkeypatch.setattr("watch_skill.vision.get_vision", fake_get_vision)
    store._maybe_describe_scenes(_Conn(), "vid")
    assert asked == [{"provider": "anthropic", "model": "claude-haiku-4-5-20251001",
                      "phase": "index.describe_scenes"}]
