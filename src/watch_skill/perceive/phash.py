"""Perceptual hash without SciPy: the same 64 bits ``imagehash.phash`` produces.

``imagehash.phash`` imports ``scipy.fftpack`` lazily, on the first frame it
hashes. Under the stdio MCP server that first frame is hashed on a job thread,
and on Windows loading SciPy's bundled OpenBLAS extension there parked the
thread in ``create_module`` for as long as anybody waited -- 25 minutes in the
longest report -- so ``watch_video`` never answered while the CLI, which runs
the same pipeline on its main thread, worked on the same machine (issue #53).

The hash needs one thing from SciPy: an unnormalised type-II DCT of a 32x32
image, of which only the 8x8 low-frequency corner is read. That corner is two
small matrix products with a fixed cosine basis, which numpy -- already
imported on the main thread by the server's warm-up -- computes directly. The
algorithm, the resize and the hex encoding follow imagehash 4.3 exactly, so a
hash stored by an earlier release still compares against one computed now.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

HASH_SIZE = 8
HIGHFREQ_FACTOR = 4


@lru_cache(maxsize=4)
def _dct_basis(size: int, keep: int) -> Any:
    """Rows of the unnormalised DCT-II matrix, as ``scipy.fftpack.dct`` defines it.

    ``y[k] = 2 * sum_n x[n] * cos(pi * k * (2n + 1) / (2N))``; only the first
    ``keep`` rows are ever read, so only those are built.
    """
    import numpy as np  # noqa: PLC0415

    n = np.arange(size, dtype=np.float64)
    k = np.arange(keep, dtype=np.float64)[:, None]
    return 2.0 * np.cos(np.pi * k * (2.0 * n + 1.0) / (2.0 * size))


def phash_bits(image: Any, hash_size: int = HASH_SIZE, highfreq_factor: int = HIGHFREQ_FACTOR) -> Any:
    """The boolean ``hash_size x hash_size`` phash matrix of a PIL image."""
    import numpy as np  # noqa: PLC0415
    from PIL import Image  # noqa: PLC0415

    if hash_size < 2:
        raise ValueError("hash_size must be at least 2")
    size = hash_size * highfreq_factor
    resample = getattr(Image, "Resampling", Image).LANCZOS
    pixels = np.asarray(image.convert("L").resize((size, size), resample), dtype=np.float64)
    basis = _dct_basis(size, hash_size)
    # Coefficients that are zero in exact arithmetic -- every AC term of a flat
    # frame, which a blank screen or a solid slide is -- come out of the matrix
    # product as +/-1e-12 noise, and the sign of noise decided bits that
    # SciPy's FFT computes as exact zeros. Rounding far below any real
    # coefficient (pixel values times 2N are in the thousands) makes them zero
    # here too.
    low = np.round(basis @ pixels @ basis.T, 6)
    return low > np.median(low)


def bits_to_hex(bits: Any) -> str:
    """imagehash's hex encoding: row-major bits, zero-padded to whole nibbles."""
    flat = "".join("1" if bit else "0" for bit in bits.flatten())
    width = -(-len(flat) // 4)
    return f"{int(flat, 2):0>{width}x}"


def phash_image(image: Any) -> str:
    """Perceptual hash of an open PIL image, as a hex string."""
    return bits_to_hex(phash_bits(image))


def phash_file(path: Path) -> str:
    """Perceptual hash of an image file, as a hex string."""
    from PIL import Image  # noqa: PLC0415

    with Image.open(path) as image:
        return phash_image(image)
