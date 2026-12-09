"""Local whisper decodes through ffmpeg, never through PyAV.

faster-whisper 1.2.1 calls ``av.open(..., metadata_errors="ignore")`` and PyAV
19 rejects the keyword, so on Windows installs that resolved the newest PyAV
every uncaptioned video failed with ``open() got an unexpected keyword
argument 'metadata_errors'`` -- while ``doctor`` reported the whisper tier as
installed (issue #50). These tests hold the two halves of the fix: the model is
handed decoded samples rather than a path, and ``doctor`` runs the decoder for
real instead of checking that a package imports.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from watch_skill.errors import TranscriptionError
from watch_skill.health import doctor
from watch_skill.health.binaries import find_binary
from watch_skill.transcribe import local, pcm

needs_ffmpeg = pytest.mark.skipif(find_binary("ffmpeg") is None, reason="ffmpeg not installed")


class _Segment:
    def __init__(self) -> None:
        self.start, self.end, self.text, self.words = 0.0, 1.0, "hello", []


def _fake_whisper(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    received: list[object] = []

    class FakeModel:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        def transcribe(self, audio: object, **kwargs: object):
            received.append(audio)
            return [_Segment()], None

    monkeypatch.setitem(sys.modules, "faster_whisper", type("fw", (), {"WhisperModel": FakeModel}))
    monkeypatch.setenv("WATCHSKILL_WHISPER_DEVICE", "cpu")
    return received


@needs_ffmpeg
def test_the_model_is_handed_samples_not_a_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    """A path would send faster-whisper through PyAV, which is what broke."""
    received = _fake_whisper(monkeypatch)
    clip = tmp_path / "clip.wav"
    clip.write_bytes(pcm.silent_wav(1.0))

    local.transcribe_local(clip, model_size="tiny")

    assert len(received) == 1
    assert not isinstance(received[0], str | Path), (
        "faster-whisper was given a path, so it decoded with PyAV -- the route "
        "that fails on PyAV 19 (issue #50)")
    assert abs(len(received[0]) - pcm.SAMPLE_RATE) < pcm.SAMPLE_RATE // 10


def test_without_ffmpeg_the_path_is_handed_over_as_before(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    received = _fake_whisper(monkeypatch)
    monkeypatch.setattr(pcm, "_ffmpeg", lambda: None)
    clip = tmp_path / "clip.wav"
    clip.write_bytes(pcm.silent_wav(0.5))

    local.transcribe_local(clip, model_size="tiny")

    assert received == [str(clip)]


@needs_ffmpeg
def test_decoding_a_clip_yields_16k_mono_floats(tmp_path: Path) -> None:
    clip = tmp_path / "two-seconds.wav"
    clip.write_bytes(pcm.silent_wav(2.0))

    samples = pcm.decode_audio(clip)

    assert str(samples.dtype) == "float32"
    assert abs(len(samples) - 2 * pcm.SAMPLE_RATE) < pcm.SAMPLE_RATE // 10


@needs_ffmpeg
def test_an_undecodable_file_is_a_structured_error(tmp_path: Path) -> None:
    junk = tmp_path / "not-audio.wav"
    junk.write_bytes(b"this is not a media file")

    with pytest.raises(TranscriptionError) as caught:
        pcm.decode_audio(junk)

    assert caught.value.code == "transcribe.decode_failed"
    assert caught.value.fix


@needs_ffmpeg
def test_doctor_runs_the_decoder_rather_than_trusting_an_import(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("importlib.util.find_spec", lambda name, *a: object())
    assert doctor.check_whisper_decode().status == "ok"

    def broken(path: object) -> object:
        raise TranscriptionError("boom", code="transcribe.decode_failed", fix="repair it")

    monkeypatch.setattr(pcm, "decode_audio", broken)
    result = doctor.check_whisper_decode()

    assert result.status == "warn", "a decoder that cannot decode must not read as healthy"
    assert "repair it" in result.message


def test_doctor_says_so_when_whisper_is_not_installed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("importlib.util.find_spec", lambda name, *a: None)
    result = doctor.check_whisper_decode()
    assert result.status == "ok"
    assert "not installed" in result.message


def test_pip_installed_cuda_runtimes_join_the_dll_search_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    for library in ("cublas", "cudnn"):
        (tmp_path / "nvidia" / library / "bin").mkdir(parents=True)
    added: list[str] = []
    monkeypatch.setattr(pcm.sys, "platform", "win32")
    monkeypatch.setattr(pcm.sys, "path", [str(tmp_path)])
    monkeypatch.setattr(pcm.os, "add_dll_directory", added.append, raising=False)

    registered = pcm.register_cuda_dll_directories()

    assert sorted(Path(p).parent.name for p in registered) == ["cublas", "cudnn"]
    assert added == registered


def test_the_cuda_search_path_is_left_alone_off_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pcm.sys, "platform", "linux")
    assert pcm.register_cuda_dll_directories() == []
