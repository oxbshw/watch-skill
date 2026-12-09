"""MCP server end-to-end via the in-process FastMCP client (stdio semantics)."""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

pytest.importorskip("fastmcp", reason="mcp extra not installed")
pytest.importorskip("scenedetect", reason="perceive extra not installed")

from fastmcp import Client  # noqa: E402

from watch_skill.surfaces.mcp.server import mcp  # noqa: E402


def _call(tool: str, **kwargs):
    async def _run():
        async with Client(mcp) as client:
            return await client.call_tool(tool, kwargs)

    return asyncio.run(_run())


def test_tools_are_registered() -> None:
    async def _list():
        async with Client(mcp) as client:
            return {t.name for t in await client.list_tools()}

    names = asyncio.run(_list())
    assert {"watch_video", "ask_video", "get_moment", "search_videos", "list_videos", "doctor"} <= names
    # the loop family: v0.6 names unchanged (compat contract) + v0.7 loop types
    assert {"loop_start", "loop_iterate", "loop_status"} <= names
    assert {"loop_video_gen", "loop_game", "loop_monitor"} <= names
    assert {"extract_chapters", "extract_bug_report", "analyze_hook"} <= names
    # v1.0 library layer
    assert {"library_synthesize", "library_overview"} <= names


def test_docs_state_the_real_tool_count() -> None:
    """Docs quoted "13 MCP tools" for three releases after the count changed.

    Nothing failed when a tool was added, so the number silently rotted in
    several pages at once. Pin the documented figure to the registry instead
    of to someone's memory.

    The pattern allows adjectives between the count and "tools". Matching only
    "N tools" and "N MCP tools" let "23 public tools" and "the other 25 tools"
    stay stale while this test passed. Files are enumerated rather than
    globbed, because a changelog entry describing an older release is correct
    at its own number.
    """
    import re
    from pathlib import Path

    async def _list():
        async with Client(mcp) as client:
            return [t.name for t in await client.list_tools()]

    count = len(asyncio.run(_list()))
    root = Path(__file__).resolve().parents[2]
    pattern = re.compile(r"(\d+)(?:\s+[A-Za-z]+){0,2}\s+tools\b")

    stale: list[str] = []
    for rel in ("README.md", "docs/getting-started.md", "docs/architecture.md",
                "docs/README.md", "docs/tools/README.md", "SECURITY.md",
                "docs/agents/windsurf.md", "templates/agent-integration/AGENTS.example.md",
                "examples/06-agent-integration/README.md", "llms.txt"):
        path = root / rel
        if not path.is_file():
            continue
        for found in pattern.findall(path.read_text(encoding="utf-8")):
            if int(found) != count:
                stale.append(f"{rel} says {found}")

    assert not stale, f"registry has {count} tools; {'; '.join(stale)}"


def test_list_videos_empty() -> None:
    result = _call("list_videos")
    assert "empty" in result.content[0].text


def test_watch_then_ask_roundtrip(sample_video: Path) -> None:
    result = _call(
        "watch_video", source=str(sample_video), question="what colors appear?", budget=8
    )
    text = result.content[0].text
    assert "video_id:" in text
    assert "# watch-skill: video report" in text
    images = [c for c in result.content if c.type == "image"]
    assert images, "watch_video returned no image blocks"

    listing = _call("list_videos")
    assert "sample clip.mp4" in listing.content[0].text or "Indexed videos" in listing.content[0].text

    asked = _call("ask_video", video=str(sample_video), question="what happens first?")
    asked_text = asked.content[0].text
    assert "confidence:" in asked_text
    assert "tokens saved" in asked_text


def test_get_moment_after_watch(sample_video: Path) -> None:
    _call("watch_video", source=str(sample_video), budget=8)
    result = _call("get_moment", video=str(sample_video), timestamp="0:06", window=4.0)
    text = result.content[0].text
    assert "Moment 00:06" in text
    images = [c for c in result.content if c.type == "image"]
    assert images


def test_ask_unknown_video_returns_structured_error() -> None:
    result = _call("ask_video", video="never-indexed", question="anything")
    assert "index.video_not_found" in result.content[0].text


@pytest.mark.parametrize(
    ("tool", "kwargs"),
    [
        ("ask_video", {"video": "never-indexed", "question": "anything"}),
        ("get_moment", {"video": "never-indexed", "timestamp": "0:01"}),
        ("contact_sheet", {"video": "never-indexed"}),
        ("watch_video", {"source": "Z:/no/such/clip.mp4"}),
    ],
)
def test_text_only_list_responses_arrive_as_plain_text(tool: str, kwargs: dict) -> None:
    """FastMCP 4 serialises a returned list that holds no image as one JSON
    array, so these tools' text-only replies (every error, and a text-first
    answer with no frames) reached the agent as ``["{\\n  \\"error\\"..."]``:
    escaped newlines, and an error object an agent could not parse as one."""
    import json

    result = _call(tool, **kwargs)
    assert [c.type for c in result.content] == ["text"]
    payload = json.loads(result.content[0].text)
    assert isinstance(payload, dict), result.content[0].text[:80]
    assert payload.get("fix")


def test_text_only_answer_is_not_a_json_array(sample_video: Path) -> None:
    _call("watch_video", source=str(sample_video), budget=8)
    asked = _call(
        "ask_video", video=str(sample_video), question="what happens first?",
        include_frames=False,
    )
    text = next(c.text for c in asked.content if c.type == "text")
    assert not text.startswith('["'), text[:80]
    assert "confidence:" in text and "\n" in text and "\\n" not in text


def test_server_source_has_no_mojibake() -> None:
    """Regression: the rebrand rewrite mangled '—'/'±' into mojibake
    ('â€”', 'آ±') inside the server instructions and tool output strings."""
    from watch_skill.surfaces.mcp import server as server_mod

    source = Path(server_mod.__file__).read_text(encoding="utf-8")
    for bad in ("â€", "آ±", "Â±"):
        assert bad not in source, f"mojibake {bad!r} in server.py"


def test_frame_cap_respected(sample_video: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WATCHSKILL_RESPONSE_FRAME_CAP", "3")
    from watch_skill.config import reset_settings

    reset_settings()
    result = _call("watch_video", source=str(sample_video), budget=10)
    images = [c for c in result.content if c.type == "image"]
    assert len(images) <= 3


def test_the_tool_reference_documents_every_tool() -> None:
    """The reference opened with "All 37 tools" and documented 35.

    The count guard above only compares numbers, so a page can state the right
    total and still omit the tools it promises. This checks the headings
    against the registry instead.
    """
    import re
    from pathlib import Path

    async def _list():
        async with Client(mcp) as client:
            return {t.name for t in await client.list_tools()}

    registered = asyncio.run(_list())
    doc = (Path(__file__).resolve().parents[2] / "docs" / "tools" / "README.md")
    headings = set(re.findall(r"^#{2,4}\s+`?([a-z_]+)`?", doc.read_text(encoding="utf-8"), re.M))
    assert not registered - headings, (
        f"tools with no section in docs/tools/README.md: {sorted(registered - headings)}")


def test_the_handshake_reports_watch_skills_version_not_the_frameworks() -> None:
    """A client asking what it is connected to must be told about this server.

    FastMCP defaults `version` to its own, so the initialize handshake reported
    the framework's version — an MCP client, and anyone reading a bug report
    from one, saw 3.4.7 for a 1.3.0rc2 server. The registry entry declares the
    package version too, and the two disagreeing sends support conversations
    to the wrong place.
    """
    from watch_skill import __version__

    assert mcp.version == __version__
