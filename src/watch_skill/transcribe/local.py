"""Local transcription via faster-whisper (CTranslate2) — the default fallback.

Fully offline: keyless users still get transcripts (the reference's biggest
functional gap). Model size auto-selects from available RAM/VRAM.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from watch_skill.errors import TranscriptionError
from watch_skill.transcribe.pcm import decode_audio, register_cuda_dll_directories
from watch_skill.transcribe.types import Segment, Transcript, Word

# (min free RAM GiB, model). Whisper CT2 int8 sizes are roughly: tiny 0.1 GB,
# base 0.15 GB, small 0.5 GB, medium 1.5 GB, large-v3 3 GB — headroom included.
_RAM_LADDER = [(24.0, "medium"), (12.0, "small"), (6.0, "base"), (0.0, "tiny")]
_GPU_MODEL = "large-v3"


def _available_ram_gib() -> float:
    """Best-effort free-RAM probe without extra dependencies."""
    try:
        import psutil  # noqa: PLC0415

        return psutil.virtual_memory().available / 1024**3
    except ImportError:
        pass
    if sys.platform == "win32":
        import ctypes

        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        stat = MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
            return stat.ullAvailPhys / 1024**3
    return 8.0  # conservative default


def has_cuda_gpu() -> bool:
    """True when an NVIDIA GPU with ≥6 GiB VRAM is visible."""
    if shutil.which("nvidia-smi") is None:
        return False
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=15.0,
        )
        if result.returncode != 0:
            return False
        return any(int(line.strip()) >= 6144 for line in result.stdout.splitlines() if line.strip())
    except (subprocess.TimeoutExpired, OSError, ValueError):
        return False


def pick_model_size() -> str:
    """Choose a faster-whisper model: what was asked for, else what fits.

    ``WATCHSKILL_WHISPER_MODEL`` wins over the probe. That variable was already
    named in the out-of-memory advice below — "try a smaller model
    (WATCHSKILL_WHISPER_MODEL=tiny)" — and nothing read it, so the one piece of
    advice that failure path offered did nothing at all.

    It is also what makes a run reproducible. Left to the probe, a machine with
    a CUDA GPU loads ``large-v3`` and one without loads ``tiny`` — a sensible
    default for a person, and a poor one for a test suite, which is why the
    offline suite pins it.
    """
    requested = os.environ.get("WATCHSKILL_WHISPER_MODEL", "").strip()
    if requested:
        return requested
    if has_cuda_gpu():
        return _GPU_MODEL
    ram = _available_ram_gib()
    for threshold, model in _RAM_LADDER:
        if ram >= threshold:
            return model
    return "tiny"


def pick_device() -> str:
    """Choose where whisper runs: what was asked for, else what is present.

    ``WATCHSKILL_WHISPER_DEVICE`` wins over the probe, and it exists because
    "an NVIDIA GPU is present" and "CTranslate2's CUDA path works on this
    machine" are different claims. A mismatched CUDA or cuDNN runtime does not
    raise — the first kernel launch simply never returns, and a transcription
    that hangs looks exactly like one that is slow. Before this there was no
    way to say "use the processor" short of hiding the GPU.

    It is also what makes the offline suite independent of the hardware under
    it: CI has no GPU and took the CPU path, while a developer machine with one
    took a path CI had never exercised.
    """
    requested = requested_device()
    if requested is not None:
        return requested
    return "cuda" if has_cuda_gpu() else "cpu"


def requested_device() -> str | None:
    """The device the environment asked for, or None when nobody asked.

    Separated from :func:`pick_device` because the answer decides something
    beyond where the model loads: a device somebody *chose* is honoured even
    when it fails, and a device this module *guessed* is not.
    """
    requested = os.environ.get("WATCHSKILL_WHISPER_DEVICE", "").strip().lower()
    return requested if requested in {"cpu", "cuda"} else None


def _decoded_input(audio_path: Path) -> Any:
    """The samples to transcribe, decoded by ffmpeg rather than by PyAV.

    Decoding once, before the device is chosen, also means a CUDA failure and
    its retry on the processor no longer decode the same file twice. Without
    an ffmpeg to run, the path is handed to faster-whisper's own decoder as
    before -- the PyAV route is a fallback, not the default.
    """
    try:
        return decode_audio(audio_path)
    except TranscriptionError as exc:
        if exc.code != "transcribe.missing_dependency":
            raise
        return str(audio_path)


def transcribe_local(
    audio_path: Path,
    model_size: str = "auto",
    language: str | None = None,
    word_timestamps: bool = False,
) -> Transcript:
    """Transcribe an audio file fully offline with faster-whisper.

    ``word_timestamps`` asks the model to align each word. It costs extra
    decoding time, so it is off unless something needs word-level citation.
    """
    try:
        from faster_whisper import WhisperModel  # noqa: PLC0415
    except ImportError as exc:
        raise TranscriptionError(
            "faster-whisper is not installed",
            code="transcribe.missing_dependency",
            fix='install the whisper extra: `uv sync --extra whisper` or `pip install "watch-skill[whisper]"`',
        ) from exc

    size = pick_model_size() if model_size == "auto" else model_size
    audio = _decoded_input(audio_path)

    def attempt(device: str) -> list[Segment]:
        """Load and run the model on one device. Raises on any failure."""
        compute = "float16" if device == "cuda" else "int8"
        print(
            f"[watch-skill] local whisper: model={size} device={device} ({compute})…",
            file=sys.stderr,
        )
        if device == "cuda":
            register_cuda_dll_directories()
        model = WhisperModel(size, device=device, compute_type=compute)
        raw_segments, _info = model.transcribe(
            audio,
            language=language,
            vad_filter=True,
            word_timestamps=word_timestamps,
        )
        collected = []
        for raw in raw_segments:
            if not raw.text.strip():
                continue
            words = [
                Word(start=round(w.start, 2), end=round(w.end, 2), text=w.word.strip())
                for w in (getattr(raw, "words", None) or [])
                if w.word.strip()
            ]
            collected.append(
                Segment(
                    start=round(raw.start, 2),
                    end=round(raw.end, 2),
                    text=raw.text.strip(),
                    words=words,
                )
            )
        return collected

    device = pick_device()
    try:
        segments = attempt(device)
    except Exception as exc:
        # A visible NVIDIA GPU and a working CTranslate2 CUDA path are
        # different claims, and `has_cuda_gpu` can only check the first. On a
        # machine with the GPU and without a matching cuDNN, loading the model
        # raises immediately -- and this used to end the transcription there,
        # reporting "no whisper rung succeeded" on a machine whose processor
        # transcribes the same clip in four seconds. The advice to set
        # WATCHSKILL_WHISPER_DEVICE=cpu was real and was buried in an error
        # nobody sees, on a path that had already given up.
        #
        # So a *guessed* CUDA is retried once on the processor. A device
        # somebody asked for is not: honouring an explicit choice matters more
        # than succeeding, and silently running elsewhere would make a
        # deliberate benchmark meaningless.
        #
        # This retry cannot rescue the other CUDA failure the module documents
        # -- a mismatched runtime whose first kernel launch never returns.
        # That one hangs rather than raising, so there is nothing here to catch
        # it, and the environment variable remains the way out.
        if device != "cuda" or requested_device() is not None:
            raise TranscriptionError(
                f"local whisper failed: {exc}",
                code="transcribe.local_failed",
                fix="try a smaller model (WATCHSKILL_WHISPER_MODEL=tiny), the "
                    "processor (WATCHSKILL_WHISPER_DEVICE=cpu), or enable cloud STT",
                details={"model": size, "device": device},
            ) from exc
        print(
            f"[watch-skill] local whisper: CUDA failed ({exc}); "
            f"retrying on the processor…",
            file=sys.stderr,
        )
        try:
            segments = attempt("cpu")
        except Exception as cpu_exc:
            raise TranscriptionError(
                f"local whisper failed on the GPU and on the processor: {cpu_exc}",
                code="transcribe.local_failed",
                fix="try a smaller model (WATCHSKILL_WHISPER_MODEL=tiny) or "
                    "enable cloud STT",
                details={"model": size, "device": "cuda->cpu",
                         "cuda_error": str(exc)},
            ) from cpu_exc
        device = "cpu"
    return Transcript(segments=segments, source=f"whisper-local ({size})")
