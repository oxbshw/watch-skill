"""Decode audio for local speech recognition with the ffmpeg the engine already needs.

faster-whisper decodes through PyAV, and its released versions pass a keyword
(``metadata_errors``) that PyAV 19 does not accept. Every Windows install that
resolved the newest PyAV therefore failed at the first uncaptioned video with
``open() got an unexpected keyword argument 'metadata_errors'`` -- after
``doctor`` had reported the whisper tier as installed. The fix upstream is
merged and unreleased, and a version pin on somebody else's decoder is a pin
that breaks again on the next release.

ffmpeg is already a hard dependency of the watch pipeline, so decoding here
removes PyAV from the path entirely: the samples handed to the model are the
same 16 kHz mono float32 array faster-whisper builds for itself.
"""
from __future__ import annotations

import os
import struct
import subprocess
import sys
from pathlib import Path
from typing import Any

from watch_skill.errors import TranscriptionError

SAMPLE_RATE = 16_000


def _ffmpeg() -> Path | None:
    from watch_skill.health.binaries import find_binary  # noqa: PLC0415

    return find_binary("ffmpeg")


def decode_audio(path: str | Path, sampling_rate: int = SAMPLE_RATE) -> Any:
    """Decode any audio or video file to a mono float32 numpy array.

    Raises :class:`TranscriptionError` with ``transcribe.decode_failed`` when
    ffmpeg cannot read the file, and ``transcribe.missing_dependency`` when
    there is no ffmpeg to run -- the caller decides whether a decoder of last
    resort is worth trying.
    """
    import numpy as np  # noqa: PLC0415

    ffmpeg = _ffmpeg()
    if ffmpeg is None:
        raise TranscriptionError(
            "ffmpeg was not found, so the audio cannot be decoded",
            code="transcribe.missing_dependency",
            fix="run `watch-skill doctor` to install ffmpeg",
        )
    command = [
        str(ffmpeg), "-nostdin", "-hide_banner", "-loglevel", "error",
        "-i", str(path),
        "-vn", "-f", "s16le", "-acodec", "pcm_s16le",
        "-ac", "1", "-ar", str(sampling_rate), "-",
    ]
    try:
        result = subprocess.run(command, capture_output=True, check=False)
    except OSError as exc:
        raise TranscriptionError(
            f"ffmpeg could not be started: {exc}",
            code="transcribe.decode_failed",
            fix="run `watch-skill doctor` to repair the ffmpeg install",
        ) from exc
    if result.returncode != 0:
        message = result.stderr.decode("utf-8", errors="replace").strip()
        raise TranscriptionError(
            f"ffmpeg could not decode the audio: {message[-400:] or 'no output'}",
            code="transcribe.decode_failed",
            fix="check that the file has an audio track and plays in a media player",
            details={"path": str(path)},
        )
    pcm = result.stdout
    usable = len(pcm) - (len(pcm) % 2)
    return np.frombuffer(pcm[:usable], dtype=np.int16).astype(np.float32) / 32768.0


def silent_wav(seconds: float = 1.0, sampling_rate: int = SAMPLE_RATE) -> bytes:
    """A valid PCM WAV of silence, built in memory -- the decode probe's fixture."""
    frames = int(seconds * sampling_rate)
    data = b"\x00\x00" * frames
    header = b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVE"
    fmt = b"fmt " + struct.pack("<IHHIIHH", 16, 1, 1, sampling_rate, sampling_rate * 2, 2, 16)
    return header + fmt + b"data" + struct.pack("<I", len(data)) + data


def register_cuda_dll_directories() -> list[str]:
    """Make pip-installed CUDA runtimes visible to CTranslate2 on Windows.

    A stock Windows machine with an NVIDIA GPU has the driver and not the CUDA
    runtime, so CTranslate2 fails with ``cublas64_12.dll is not found``. The
    ``nvidia-cublas-cu12`` and ``nvidia-cudnn-cu12`` wheels carry those DLLs,
    but Windows resolves a native dependency from the DLL search path, which
    ``PATH`` no longer feeds for extension modules -- ``os.add_dll_directory``
    is the only way in. Returns the directories it added; a no-op elsewhere.
    """
    if sys.platform != "win32" or not hasattr(os, "add_dll_directory"):
        return []
    added: list[str] = []
    for entry in sys.path:
        root = Path(entry) / "nvidia"
        if not root.is_dir():
            continue
        for library in ("cublas", "cudnn", "cuda_runtime", "cuda_nvrtc"):
            candidate = root / library / "bin"
            if candidate.is_dir() and str(candidate) not in added:
                try:
                    os.add_dll_directory(str(candidate))
                except OSError:
                    continue
                added.append(str(candidate))
    return added
