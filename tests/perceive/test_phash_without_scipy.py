"""The frame hash never imports SciPy, and still equals imagehash's.

Issue #53: under the stdio MCP server, ``imagehash.phash`` imported
``scipy.fftpack`` on the job thread, and on Windows loading SciPy's OpenBLAS
extension there never returned -- ``watch_video`` hung forever while the CLI
worked. The hash only ever needed an 8x8 corner of a DCT, which numpy computes
directly. Two things must hold: SciPy is never imported, and the hex digests
are the ones earlier releases stored in the index, because frames are aligned
across recordings by comparing them.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
Image = pytest.importorskip("PIL.Image")

from watch_skill.perceive import scenes  # noqa: E402
from watch_skill.perceive.phash import phash_file  # noqa: E402


def _fixtures(directory: Path) -> list[Path]:
    rng = np.random.default_rng(7)
    rows, cols = np.indices((90, 160))
    images = {
        "black": np.zeros((90, 160, 3), np.uint8),
        "white": np.full((90, 160, 3), 255, np.uint8),
        "gray": np.full((90, 160, 3), 128, np.uint8),
        "hgrad": np.repeat((cols * 255 // 159).astype(np.uint8)[..., None], 3, 2),
        "vgrad": np.repeat((rows * 255 // 89).astype(np.uint8)[..., None], 3, 2),
        "checker": np.repeat((((rows + cols) // 8 % 2) * 255).astype(np.uint8)[..., None], 3, 2),
        "split": np.concatenate([np.zeros((90, 80, 3), np.uint8),
                                 np.full((90, 80, 3), 255, np.uint8)], 1),
        "noise": rng.integers(0, 256, (90, 160, 3), dtype=np.uint8),
        "blocks": np.kron(rng.integers(0, 256, (9, 16, 3), dtype=np.uint8),
                          np.ones((10, 10, 1), np.uint8)),
    }
    paths = []
    for name, pixels in images.items():
        path = directory / f"{name}.png"
        Image.fromarray(pixels).save(path)
        paths.append(path)
    return paths


def test_hashing_a_frame_never_imports_scipy(tmp_path: Path) -> None:
    """In a fresh interpreter, because this process may have SciPy loaded already."""
    frame = tmp_path / "frame.png"
    Image.fromarray(np.full((48, 64, 3), 90, np.uint8)).save(frame)
    probe = (
        "import sys\n"
        "from pathlib import Path\n"
        "from watch_skill.perceive.scenes import compute_phash\n"
        "from watch_skill.live.detect import _phash\n"
        f"compute_phash(Path({str(frame)!r}))\n"
        f"_phash(Path({str(frame)!r}))\n"
        "print('scipy' in sys.modules)\n"
    )
    result = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True,
                            timeout=120)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "False", (
        "hashing a frame imported SciPy -- the import that deadlocks the MCP job "
        "thread on Windows (issue #53)")


def test_the_digest_is_the_one_imagehash_gives(tmp_path: Path) -> None:
    imagehash = pytest.importorskip("imagehash")
    for path in _fixtures(tmp_path):
        with Image.open(path) as image:
            expected = str(imagehash.phash(image))
        assert phash_file(path) == expected, f"{path.name}: stored hashes would stop comparing"


def test_scenes_hashes_through_the_scipy_free_path(tmp_path: Path) -> None:
    path = _fixtures(tmp_path)[-1]
    assert scenes.compute_phash(path) == phash_file(path)
    assert len(scenes.compute_phash(path)) == 16
