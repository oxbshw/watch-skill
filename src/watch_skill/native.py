"""Optional Rust accelerators, with the pure-Python answer always available.

``watch-skill-native`` is a separate wheel (``pip install "watch-skill[native]"``)
built from ``native/`` in this repository. When it imports, the functions here
call into it; when it does not -- a platform without a wheel, a source install,
``WATCHSKILL_NATIVE=0`` -- they compute the same answer in Python. Nothing in
the engine may depend on the native module being present, and the test suite
holds both paths to the same results.
"""
from __future__ import annotations

import os
from functools import lru_cache
from typing import Any


@lru_cache(maxsize=1)
def _module() -> Any | None:
    if os.environ.get("WATCHSKILL_NATIVE", "").strip().lower() in {"0", "false", "off", "no"}:
        return None
    try:
        import watch_skill_native  # noqa: PLC0415
    except ImportError:
        return None
    return watch_skill_native


def available() -> bool:
    """True when the Rust accelerators are importable and enabled."""
    return _module() is not None


def version() -> str | None:
    module = _module()
    return getattr(module, "__version__", None) if module else None


def cosine_scores(query: list[float], rows: list[tuple[bytes, int]]) -> list[float] | None:
    """Cosine of ``query`` against each ``(blob, dim)`` row, or ``None``.

    ``None`` means "use the Python path": the module is absent, or a row could
    not be read at its declared width -- a corrupt index is the Python path's
    business, because it already knows how to report one.
    """
    module = _module()
    if module is None:
        return None
    scores = module.cosine_scores([float(v) for v in query], rows)
    if any(score is None for score in scores):
        return None
    return scores


def hamming_many(probe: str, others: list[str]) -> list[int]:
    """Hamming distance from hex hash ``probe`` to each of ``others``."""
    module = _module()
    if module is not None:
        return list(module.hamming_many(probe, list(others)))
    distances = []
    for other in others:
        try:
            distances.append((int(probe, 16) ^ int(other, 16)).bit_count())
        except ValueError:
            distances.append(128)
    return distances
