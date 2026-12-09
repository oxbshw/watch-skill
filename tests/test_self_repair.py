"""The self_repair setting: an operator who turns it off gets no automatic
installs and no yt-dlp self-update from any surface."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from watch_skill.acquire import ytdlp
from watch_skill.config import reset_settings
from watch_skill.errors import AcquisitionError


def _broken_once(url: str, out_dir: Path, audio_only: bool) -> dict:
    raise AcquisitionError(
        "no media",
        code="acquire.ytdlp_failed",
        details={"stderr_tail": "ERROR: Unable to extract player response"},
    )


def test_breakage_without_self_repair_does_not_update(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("WATCHSKILL_SELF_REPAIR", "false")
    reset_settings()
    updates: list[Path] = []
    monkeypatch.setattr(ytdlp, "_download_once", _broken_once)
    monkeypatch.setattr(ytdlp, "update_yt_dlp", lambda p: updates.append(p) or True)
    monkeypatch.setattr(ytdlp, "require_binary", lambda name: tmp_path / "yt-dlp.exe")

    with pytest.raises(AcquisitionError) as caught:
        ytdlp.download("https://example.com/v", tmp_path)

    assert updates == []
    assert caught.value.code == "acquire.ytdlp_breakage"
    assert "yt-dlp -U" in caught.value.fix


def test_breakage_with_self_repair_still_updates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reset_settings()
    attempts = {"n": 0}

    def flaky(url: str, out_dir: Path, audio_only: bool) -> dict:
        attempts["n"] += 1
        if attempts["n"] == 1:
            _broken_once(url, out_dir, audio_only)
        return {"video_path": tmp_path / "media.mp4", "subtitle_path": None, "info": {}}

    updates: list[Path] = []
    monkeypatch.setattr(ytdlp, "_download_once", flaky)
    monkeypatch.setattr(ytdlp, "update_yt_dlp", lambda p: updates.append(p) or True)
    monkeypatch.setattr(ytdlp, "require_binary", lambda name: tmp_path / "yt-dlp.exe")

    ytdlp.download("https://example.com/v", tmp_path)
    assert len(updates) == 1


class _Report:
    ok = True

    def to_dict(self) -> dict[str, Any]:
        return {"ok": True}

    def __getattr__(self, name: str) -> Any:
        return []


@pytest.fixture()
def doctor_calls(monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    calls: list[bool] = []

    def fake_run_doctor(fix: bool = False, **_: Any) -> _Report:
        calls.append(fix)
        return _Report()

    from watch_skill.health import doctor

    monkeypatch.setattr(doctor, "run_doctor", fake_run_doctor)
    return calls


@pytest.mark.parametrize(("setting", "expected"), [("false", False), ("true", True)])
def test_rest_doctor_follows_setting(
    monkeypatch: pytest.MonkeyPatch, doctor_calls: list[bool], setting: str, expected: bool
) -> None:
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from watch_skill.surfaces.api import create_app

    monkeypatch.setenv("WATCHSKILL_SELF_REPAIR", setting)
    reset_settings()
    client = TestClient(create_app())
    assert client.post("/v1/doctor").status_code == 200
    assert client.post("/v1/doctor?fix=false").status_code == 200
    assert doctor_calls == [expected, False]


def test_mcp_doctor_follows_setting(
    monkeypatch: pytest.MonkeyPatch, doctor_calls: list[bool]
) -> None:
    pytest.importorskip("fastmcp")
    import asyncio

    from fastmcp import Client

    from watch_skill.surfaces.mcp.server import mcp

    monkeypatch.setenv("WATCHSKILL_SELF_REPAIR", "false")
    reset_settings()

    async def _run() -> None:
        async with Client(mcp) as client:
            await client.call_tool("doctor", {})

    asyncio.run(_run())
    assert doctor_calls == [False]


def test_cli_doctor_follows_setting(
    monkeypatch: pytest.MonkeyPatch, doctor_calls: list[bool]
) -> None:
    from typer.testing import CliRunner

    from watch_skill.surfaces.cli.main import app

    monkeypatch.setenv("WATCHSKILL_SELF_REPAIR", "false")
    reset_settings()
    runner = CliRunner()
    runner.invoke(app, ["doctor"])
    runner.invoke(app, ["doctor", "--fix"])
    assert doctor_calls == [False, True]
