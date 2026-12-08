"""The Rust accelerators give the Python answers, and their absence changes nothing.

``watch-skill-native`` is optional. These tests run the Python twins always,
and compare the two paths whenever the native wheel is installed.
"""
from __future__ import annotations

import struct

import pytest

from watch_skill import native
from watch_skill.index import retrieval

np = pytest.importorskip("numpy")


@pytest.fixture(autouse=True)
def _fresh_module_lookup():
    native._module.cache_clear()
    yield
    native._module.cache_clear()


def _rows(vectors: list[list[float]], widths: list[int]) -> list[dict]:
    rows = []
    for vector, width in zip(vectors, widths, strict=True):
        code = "e" if width == 2 else "f"
        rows.append({"vector": struct.pack(f"<{len(vector)}{code}", *vector), "dim": len(vector)})
    return rows


def _numpy_scores(query: list[float], rows: list[dict], monkeypatch) -> list[float]:
    monkeypatch.setenv("WATCHSKILL_NATIVE", "0")
    native._module.cache_clear()
    try:
        return retrieval._batch_cosine(query, rows)
    finally:
        monkeypatch.delenv("WATCHSKILL_NATIVE")
        native._module.cache_clear()


def test_the_switch_turns_the_accelerator_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WATCHSKILL_NATIVE", "0")
    assert native.available() is False
    assert native.cosine_scores([1.0], [(b"\x00\x00\x80\x3f", 1)]) is None


def test_python_hamming_counts_bits_and_treats_garbage_as_far() -> None:
    assert native.hamming_many("ff00", ["ff00", "ff01", "00ff", "nothex"])[:3] == [0, 1, 16]
    assert native.hamming_many("ff00", ["nothex"])[0] >= 64


@pytest.mark.skipif(not native.available(), reason="watch-skill-native not installed")
def test_native_scores_match_numpy_at_mixed_widths(monkeypatch: pytest.MonkeyPatch) -> None:
    rng = np.random.default_rng(3)
    vectors = rng.normal(size=(300, 384)).astype(np.float32).tolist()
    widths = [2 if i % 3 == 0 else 4 for i in range(300)]
    rows = _rows(vectors, widths)
    query = rng.normal(size=384).astype(np.float32).tolist()

    expected = _numpy_scores(query, rows, monkeypatch)
    got = retrieval._batch_cosine(query, rows)

    assert len(got) == len(expected)
    assert max(abs(a - b) for a, b in zip(got, expected, strict=True)) < 1e-4
    assert np.argsort(got)[-10:].tolist() == np.argsort(expected)[-10:].tolist()


@pytest.mark.skipif(not native.available(), reason="watch-skill-native not installed")
def test_a_corrupt_row_sends_the_scan_back_to_python() -> None:
    rows = [(struct.pack("<2f", 1.0, 0.0), 2), (b"\x00\x01\x02", 2)]
    assert native.cosine_scores([1.0, 0.0], rows) is None


@pytest.mark.skipif(not native.available(), reason="watch-skill-native not installed")
def test_native_hamming_matches_python(monkeypatch: pytest.MonkeyPatch) -> None:
    hashes = ["8000000000000000", "ffffffffffffffff", "0123456789abcdef", "zz"]
    fast = native.hamming_many("0f0f0f0f0f0f0f0f", hashes)
    monkeypatch.setenv("WATCHSKILL_NATIVE", "0")
    native._module.cache_clear()
    slow = native.hamming_many("0f0f0f0f0f0f0f0f", hashes)
    assert fast[:3] == slow[:3]
    assert fast[3] >= 64 and slow[3] >= 64
