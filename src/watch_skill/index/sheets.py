"""Contact sheets for an indexed video: its frames, time-labelled, in a grid."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from watch_skill.config import get_settings
from watch_skill.errors import IndexError_
from watch_skill.index.db import connect
from watch_skill.perceive.contact_sheet import build_contact_sheets

MAX_GRID_SIDE = 8


@dataclass
class ContactSheet:
    """One grid image and the frame times it shows, in reading order."""

    path: Path
    timestamps: list[float]

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "first": self.timestamps[0],
            "last": self.timestamps[-1],
            "timestamps": self.timestamps,
        }


@dataclass
class ContactSheets:
    video_id: str
    frame_count: int
    columns: int
    rows: int
    sheets: list[ContactSheet] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "video_id": self.video_id,
            "frame_count": self.frame_count,
            "grid": f"{self.columns}x{self.rows}",
            "sheets": [sheet.to_dict() for sheet in self.sheets],
        }


def contact_sheets(
    video_id_or_source: str,
    start: float | None = None,
    end: float | None = None,
    columns: int = 4,
    rows: int = 4,
    allow_stale: bool = False,
) -> ContactSheets:
    """Grid images of an indexed video's frames, optionally within a range."""
    from watch_skill.index.store import get_video, require_current  # noqa: PLC0415

    for name, value in (("columns", columns), ("rows", rows)):
        if not 1 <= value <= MAX_GRID_SIDE:
            raise IndexError_(
                f"{name}={value} is outside 1..{MAX_GRID_SIDE}",
                code="index.bad_sheet_layout",
                fix=f"pass {name} between 1 and {MAX_GRID_SIDE}; the default 4x4 suits most videos",
            )
    video = get_video(video_id_or_source)
    if video is None:
        raise IndexError_(
            f"video not indexed: {video_id_or_source}",
            code="index.video_not_found",
            fix="run watch_video on it first",
        )
    require_current(video_id_or_source, allow_stale=allow_stale)

    lo = start if start is not None else float("-inf")
    hi = end if end is not None else float("inf")
    conn = connect()
    try:
        rows_ = conn.execute(
            "SELECT timestamp, frame_path FROM scenes WHERE video_id = ? ORDER BY timestamp",
            (video["id"],),
        ).fetchall()
    finally:
        conn.close()
    frames = [
        (float(r["timestamp"]), Path(r["frame_path"]))
        for r in rows_
        if r["frame_path"] and lo <= float(r["timestamp"]) <= hi
    ]
    if not frames:
        raise IndexError_(
            f"no indexed frames for {video['id']} in the requested range",
            code="index.no_frames",
            fix="widen start/end, or re-watch the video without --transcript-only "
                "so it has frames",
        )

    out_dir = get_settings().data_dir / "frames" / video["id"] / "sheets"
    stem = f"sheet_{_tag(start)}-{_tag(end)}_{columns}x{rows}"
    paths = build_contact_sheets(frames, out_dir, columns=columns, rows=rows, stem=stem)
    per_sheet = columns * rows
    ordered = sorted(ts for ts, _ in frames)
    sheets = [
        ContactSheet(path, ordered[i * per_sheet:(i + 1) * per_sheet])
        for i, path in enumerate(paths)
    ]
    return ContactSheets(video["id"], len(frames), columns, rows, sheets)


def _tag(value: float | None) -> str:
    return "all" if value is None else f"{value:g}".replace(".", "_")
