"""Write-ups for a purpose say only what the index observed, each with its time."""
from __future__ import annotations

import asyncio
import json
import re

import pytest

from watch_skill.errors import WatchSkillError
from watch_skill.extract.writeup import KINDS, extract_writeup


@pytest.fixture
def indexed(tmp_path, monkeypatch):
    """Two spoken lines, two frames, some screen text, in one tiny video."""
    from watch_skill import config
    from watch_skill.index.db import connect

    monkeypatch.setenv("WATCHSKILL_INDEX_PATH", str(tmp_path / "index.db"))
    config.reset_settings()
    conn = connect()
    try:
        conn.execute(
            "INSERT INTO videos (id, source, title, duration_seconds, transcript_source)"
            " VALUES (?, ?, ?, ?, ?)",
            ("vid123", "demo.mp4", "Demo clip", 30.0, "whisper-local (tiny)"),
        )
        for start, end, text in (
            (1.0, 4.0, "Open the checkout page and add one item."),
            (10.0, 13.0, "Now press Pay and the server returns error 502."),
        ):
            conn.execute(
                "INSERT INTO segments (video_id, start, end, text) VALUES (?, ?, ?, ?)",
                ("vid123", start, end, text),
            )
        for ts, path, desc in ((0.5, "/frames/a.jpg", "checkout screen"),
                               (11.0, "/frames/b.jpg", "error banner")):
            conn.execute(
                "INSERT INTO scenes (video_id, scene_id, timestamp, frame_path, description)"
                " VALUES (?, ?, ?, ?, ?)",
                ("vid123", 1, ts, path, desc),
            )
        conn.execute(
            "INSERT INTO ocr_blocks (video_id, timestamp, text) VALUES (?, ?, ?)",
            ("vid123", 11.0, "502 Bad Gateway"),
        )
        conn.commit()
    finally:
        conn.close()
    return "vid123"


_TIME = re.compile(r"`\d+:\d{2}`")


@pytest.mark.parametrize("kind", ["how-to", "sop", "pr-description"])
def test_every_line_of_evidence_carries_its_time(indexed: str, kind: str) -> None:
    text = extract_writeup(indexed, kind=kind)
    evidence = [line for line in text.splitlines()
                if line.lstrip().startswith(("- On screen", "- Said", "- Frame", "- `"))]
    assert evidence, text
    assert all(_TIME.search(line) for line in evidence), text
    assert "502 Bad Gateway" in text or "error 502" in text


def test_how_to_numbers_the_steps_and_states_its_limits(indexed: str) -> None:
    text = extract_writeup(indexed, kind="how-to")
    assert text.startswith("# How to: Demo clip")
    assert re.search(r"^1\. \*\*", text, flags=re.MULTILINE)
    assert "not a list its author wrote" in text


def test_a_pr_description_never_calls_a_recording_proof(indexed: str) -> None:
    text = extract_writeup(indexed, kind="pr-description")
    assert "not proof that the change works" in text
    assert "proof that the change works." not in text.replace("not proof that the change works", "")


def test_the_same_index_renders_the_same_bytes(indexed: str) -> None:
    for kind in KINDS:
        assert extract_writeup(indexed, kind=kind) == extract_writeup(indexed, kind=kind)


def test_notes_kind_is_the_existing_notes_document(indexed: str) -> None:
    from watch_skill.extract.notes import build_notes, render_notes

    assert extract_writeup(indexed, kind="notes") == render_notes(build_notes(indexed))


def test_unknown_kind_and_unknown_video_fail_with_a_fix(indexed: str) -> None:
    with pytest.raises(WatchSkillError) as kind:
        extract_writeup(indexed, kind="essay")
    assert kind.value.code == "index.bad_writeup_kind" and "how-to" in kind.value.fix
    with pytest.raises(WatchSkillError) as video:
        extract_writeup("nope", kind="sop")
    assert video.value.code == "index.video_not_found"


def test_every_surface_serves_the_same_writeup(indexed: str) -> None:
    pytest.importorskip("fastmcp")
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from fastmcp import Client
    from typer.testing import CliRunner

    from watch_skill.surfaces.api import create_app
    from watch_skill.surfaces.cli.main import app as cli
    from watch_skill.surfaces.mcp.server import mcp

    async def _call():
        async with Client(mcp) as client:
            result = await client.call_tool("extract_writeup", {"video": indexed, "kind": "sop"})
            return result.content[0].text

    via_mcp = asyncio.run(_call())
    via_rest = TestClient(create_app()).get(
        f"/v1/videos/{indexed}/writeup", params={"kind": "sop"}).json()["markdown"]
    via_cli = CliRunner().invoke(cli, ["writeup", indexed, "--kind", "sop"]).stdout
    assert via_mcp == via_rest == via_cli.rstrip("\n") + "\n"
    bad = json.loads(asyncio.run(_bad_call(mcp, indexed)))
    assert bad["error"] == "index.bad_writeup_kind"


async def _bad_call(mcp, video):
    from fastmcp import Client

    async with Client(mcp) as client:
        result = await client.call_tool("extract_writeup", {"video": video, "kind": "essay"})
        return result.content[0].text
