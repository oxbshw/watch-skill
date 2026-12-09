"""Which vision model actually answers: the configured one, or a local one.

The default providers are cloud providers, and most people never set a key.
They got answers assembled from retrieval alone even with a capable vision
model already pulled into Ollama on the same machine. When the configured
provider has no key, a vision model the local Ollama already has stands in.
Nothing is pulled, installed or started here: only a model that is already
there, on a server that is already answering, and only if the policy allows
local model calls.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Literal

import httpx

from watch_skill.config import get_settings
from watch_skill.errors import PolicyError
from watch_skill.policy import Channel, guard_egress
from watch_skill.vision.registry import PROVIDERS

Tier = Literal["cheap", "strong"]

# Best first for answering questions about frames at the sizes people run
# locally. A name match is only a ranking; a server that reports
# capabilities must also say "vision", which is what rules out text-only
# siblings such as gemma3:1b.
VISION_FAMILIES: tuple[str, ...] = (
    "qwen3-vl", "qwen2.5vl", "gemma3", "mistral-small3", "llama3.2-vision",
    "minicpm-v", "granite3.2-vision", "llava", "moondream",
)
_MAX_MODELS_PROBED = 20
_PROBE_TIMEOUT = 1.5
_CACHE_SECONDS = 60.0
_cache: dict[str, tuple[float, str | None]] = {}


@dataclass(frozen=True)
class ResolvedVision:
    provider: str
    model: str
    local_fallback: bool = False


def resolve_tier(tier: Tier, settings: Any = None) -> ResolvedVision:
    """The provider and model a tier will really use.

    ``settings`` lets a caller that was handed a settings object resolve
    against that one rather than the process-wide settings.
    """
    settings = settings if settings is not None else get_settings()
    provider = getattr(settings, f"vision_{tier}_provider")
    model = getattr(settings, f"vision_{tier}_model", "")
    configured = ResolvedVision(provider, model)
    if not getattr(settings, "vision_local_fallback", False) or has_key(provider, settings):
        return configured
    local = find_local_vision_model()
    return ResolvedVision("ollama", local, True) if local else configured


def plan_for_tier(tier: Tier, frames: int = 0) -> dict:
    """``policy.execution_plan`` for the model this tier will really use."""
    from watch_skill.policy import execution_plan  # noqa: PLC0415

    resolved = resolve_tier(tier)
    plan = execution_plan(
        phase=f"vision.{tier}", provider=resolved.provider, model=resolved.model,
        frames=frames,
    )
    plan["local_fallback"] = resolved.local_fallback
    return plan


def has_key(provider: str, settings: Any = None) -> bool:
    """True when the provider needs no key or has one set."""
    spec = PROVIDERS.get(provider)
    if spec is None or spec.key_setting is None:
        return True
    settings = settings if settings is not None else get_settings()
    key = getattr(settings, spec.key_setting, None)
    return key is not None and bool(key.get_secret_value().strip())


def find_local_vision_model() -> str | None:
    """The best vision model already pulled into the local Ollama, or None."""
    base = get_settings().ollama_base_url.rstrip("/")
    now = time.monotonic()
    cached = _cache.get(base)
    if cached is not None and cached[0] > now:
        return cached[1]
    try:
        guard_egress(Channel.LOCAL_MODEL, provider="ollama")
    except PolicyError:
        return None
    found = _probe(base)
    _cache[base] = (now + _CACHE_SECONDS, found)
    return found


def forget_local_vision() -> None:
    """Drop the cached probe, so the next call looks again."""
    _cache.clear()


def _probe(base: str) -> str | None:
    try:
        tags = httpx.get(f"{base}/api/tags", timeout=_PROBE_TIMEOUT)
        tags.raise_for_status()
        names = [m.get("name", "") for m in tags.json().get("models", [])]
    except (httpx.HTTPError, ValueError, AttributeError):
        return None
    ranked = sorted(
        (n for n in names if n), key=lambda n: (_family_rank(n), n)
    )[:_MAX_MODELS_PROBED]
    for name in ranked:
        capabilities = _capabilities(base, name)
        if capabilities is None:
            # An older server that does not report capabilities: trust the
            # family name and nothing else.
            if _family_rank(name) < len(VISION_FAMILIES):
                return name
            continue
        if "vision" in capabilities:
            return name
    return None


def _capabilities(base: str, name: str) -> list[str] | None:
    try:
        shown = httpx.post(f"{base}/api/show", json={"model": name}, timeout=_PROBE_TIMEOUT)
        shown.raise_for_status()
        data = shown.json()
    except (httpx.HTTPError, ValueError):
        return []
    caps = data.get("capabilities") if isinstance(data, dict) else None
    return list(caps) if isinstance(caps, list) else None


def _family_rank(name: str) -> int:
    base = name.split(":", 1)[0].split("/")[-1].lower()
    for rank, family in enumerate(VISION_FAMILIES):
        if base == family or base.startswith(family):
            return rank
    return len(VISION_FAMILIES)
