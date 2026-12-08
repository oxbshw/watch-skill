"""Contact sheets: every indexed frame, time-labelled, in few images."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

pytest.importorskip("PIL", reason="perceive extra not installed")

from PIL import Image  # noqa: E402

from watch_skill.errors import IndexError_, PerceptionError  # noqa: E402
from watch_skill.perceive.contact_sheet import build_contact_sheets  # noqa: E402


def _frames(tmp_path: Path, count: int) -> list[tuple[float, Path]]:
    out = []
    for i in range(count):
        path = tmp_path / f"f{i:03d}.jpg"
        Image.new("RGB", (160, 90), (i * 10 % 255, 40, 200)).save(path)
        out.append((float(i * 5), path))
    return out


def test_sheets_page_in_time_order_and_trim_the_last_grid(tmp_path: Path) -> None:
    frames = _frames(tmp_path, 20)
    sheets = build_contact_sheets(list(reversed(frames)), tmp_path / "out", thumb_width=100)
    assert [p.name for p in sheets] == ["sheet_01.jpg", "sheet_02.jpg"]
    with Image.open(sheets[0]) as first, Image.open(sheets[1]) as second:
        assert first.size == (400, 4 * 56)
        assert second.size == (400, 56)  # 4 frames left: one row, not four


def test_an_unreadable_frame_keeps_its_cell(tmp_path: Path) -> None:
    frames = _frames(tmp_path, 5)
    frames[2][1].write_bytes(b"not a jpeg")
    sheets = build_contact_sheets(frames, tmp_path / "out", columns=5, rows=1, thumb_width=100)
    with Image.open(sheets[0]) as sheet:
        assert sheet.size == (500, 56)
        # the unreadable cell is background, its neighbours are not
        assert sheet.getpixel((250, 20)) == pytest.approx((16, 16, 16), abs=12)
        assert sheet.getpixel((350, 20)) != pytest.approx((16, 16, 16), abs=12)


def test_bad_layout_is_refused_with_a_fix(tmp_path: Path) -> None:
    with pytest.raises(PerceptionError) as caught:
        build_contact_sheets(_frames(tmp_path, 1), tmp_path, columns=0)
    assert caught.value.code == "perceive.bad_sheet_layout" and caught.value.fix


@pytest.fixture()
def indexed(sample_video: Path, tmp_path: Path) -> str:
    pytest.importorskip("scenedetect", reason="perceive extra not installed")
    from watch_skill.index.store import index_watch_result
    from watch_skill.watch import watch

    result = watch(str(sample_video), out_dir=tmp_path / "work", run_ocr=False,
                   allow_local_whisper=False, allow_cloud_stt=False)
    return index_watch_result(result, describe_scenes=False)


def test_engine_covers_every_indexed_frame(indexed: str) -> None:
    from watch_skill.index.db import connect
    from watch_skill.index.sheets import contact_sheets

    conn = connect()
    stored = [r["timestamp"] for r in conn.execute(
        "SELECT timestamp FROM scenes WHERE video_id = ? ORDER BY timestamp", (indexed,))]
    conn.close()

    result = contact_sheets(indexed, columns=2, rows=2)
    shown = [ts for sheet in result.sheets for ts in sheet.timestamps]
    assert shown == stored and result.frame_count == len(stored)
    assert all(sheet.path.is_file() for sheet in result.sheets)
    assert all(len(sheet.timestamps) <= 4 for sheet in result.sheets)

    ranged = contact_sheets(indexed, start=4.0, end=8.0)
    assert all(4.0 <= ts <= 8.0 for s in ranged.sheets for ts in s.timestamps)


def test_engine_refuses_rather_than_returning_nothing(indexed: str) -> None:
    from watch_skill.index.sheets import contact_sheets

    with pytest.raises(IndexError_) as empty:
        contact_sheets(indexed, start=500.0, end=600.0)
    assert empty.value.code == "index.no_frames"
    with pytest.raises(IndexError_) as unknown:
        contact_sheets("not-a-video")
    assert unknown.value.code == "index.video_not_found"
    with pytest.raises(IndexError_) as layout:
        contact_sheets(indexed, columns=9)
    assert layout.value.code == "index.bad_sheet_layout"


def test_every_surface_serves_the_same_sheets(indexed: str) -> None:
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
            return await client.call_tool("contact_sheet", {"video": indexed})

    blocks = asyncio.run(_call()).content
    assert "Contact sheets for" in blocks[0].text
    assert sum(1 for b in blocks if b.type == "image") >= 1

    body = TestClient(create_app()).get(f"/v1/videos/{indexed}/contact-sheet").json()
    cli_out = json.loads(CliRunner().invoke(cli, ["contact-sheet", indexed, "--json"]).stdout)
    assert body["sheets"] == cli_out["sheets"]
    assert body["frame_count"] == cli_out["frame_count"] > 0


@pytest.mark.parametrize(("ts", "label"), [(4.88, "00:04.9"), (4.0, "00:04.0"),
                                           (59.96, "01:00.0"), (3725.31, "1:02:05.3")])
def test_cell_labels_keep_tenths_and_parse_back(ts: float, label: str) -> None:
    from watch_skill.perceive.budget import parse_time
    from watch_skill.perceive.contact_sheet import cell_label

    assert cell_label(ts) == label
    assert parse_time(label) == pytest.approx(ts, abs=0.05)
