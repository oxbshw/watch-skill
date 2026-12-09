"""Contact sheets: many frames, each labelled with its time, in one image.

A response carries at most ``response_frame_cap`` images, so an agent looking
at a 100-frame video saw twelve of them. Sixteen thumbnails to a sheet lets
the same cap show the whole video, and every cell still says when it is from,
so a sheet is evidence an agent can cite rather than a mood board.
"""
from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from watch_skill.errors import PerceptionError
from watch_skill.perceive.budget import format_time

_LABEL_PAD = 4
_BACKGROUND = (16, 16, 16)


def _pil():
    try:
        from PIL import Image, ImageDraw, ImageFont  # noqa: PLC0415
    except ImportError as exc:
        raise PerceptionError(
            "contact sheets need Pillow",
            code="perceive.missing_dependency",
            fix='install the perceive extra: pip install "watch-skill[perceive]"',
        ) from exc
    return Image, ImageDraw, ImageFont


def build_contact_sheets(
    frames: Sequence[tuple[float, Path]],
    out_dir: Path,
    columns: int = 4,
    rows: int = 4,
    thumb_width: int = 320,
    stem: str = "sheet",
) -> list[Path]:
    """Write one JPEG per ``columns * rows`` frames, in time order.

    A frame that cannot be read becomes a labelled blank cell instead of
    vanishing: a missing cell would shift every later frame's position and
    make the sheet look complete when it is not.
    """
    if columns < 1 or rows < 1:
        raise PerceptionError(
            f"a contact sheet needs at least one row and column, got {columns}x{rows}",
            code="perceive.bad_sheet_layout",
            fix="pass columns and rows of 1 or more (the default is 4x4)",
        )
    Image, ImageDraw, ImageFont = _pil()
    ordered = sorted(frames, key=lambda item: item[0])
    if not ordered:
        return []
    cell_w = thumb_width
    cell_h = _cell_height(Image, ordered, cell_w)
    font = _font(ImageFont, max(12, cell_h // 12))
    per_sheet = columns * rows
    out_dir.mkdir(parents=True, exist_ok=True)

    written: list[Path] = []
    for page, offset in enumerate(range(0, len(ordered), per_sheet)):
        chunk = ordered[offset:offset + per_sheet]
        used_rows = -(-len(chunk) // columns)
        sheet = Image.new("RGB", (cell_w * columns, cell_h * used_rows), _BACKGROUND)
        draw = ImageDraw.Draw(sheet)
        for slot, (timestamp, path) in enumerate(chunk):
            x, y = (slot % columns) * cell_w, (slot // columns) * cell_h
            thumb = _thumbnail(Image, path, cell_w, cell_h)
            if thumb is not None:
                sheet.paste(thumb, (x + (cell_w - thumb.width) // 2, y + (cell_h - thumb.height) // 2))
            label = cell_label(timestamp) + ("" if thumb is not None else " (unreadable)")
            _label(draw, font, label, x, y + cell_h)
        dest = out_dir / f"{stem}_{page + 1:02d}.jpg"
        sheet.save(dest, "JPEG", quality=85)
        written.append(dest)
    return written


def cell_label(timestamp: float) -> str:
    """``MM:SS.s``: whole seconds put a focused run's frames under one label.

    ``parse_time`` reads it back, so a cell's label is a valid ``get_moment``
    timestamp as printed.
    """
    tenths = round(timestamp * 10)
    return f"{format_time(tenths // 10)}.{tenths % 10}"


def _cell_height(Image, frames: Sequence[tuple[float, Path]], cell_w: int) -> int:
    """The first readable frame sets the aspect ratio; 16:9 if none can be read."""
    for _, path in frames:
        try:
            with Image.open(path) as img:
                if img.width > 0:
                    return max(1, round(cell_w * img.height / img.width))
        except OSError:
            continue
    return round(cell_w * 9 / 16)


def _thumbnail(Image, path: Path, cell_w: int, cell_h: int):
    try:
        with Image.open(path) as img:
            thumb = img.convert("RGB")
    except OSError:
        return None
    thumb.thumbnail((cell_w, cell_h), Image.Resampling.LANCZOS)
    return thumb


def _font(ImageFont, size: int):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow without sized default fonts
        return ImageFont.load_default()


def _label(draw, font, text: str, x: int, bottom: int) -> None:
    left, top, right, low = draw.textbbox((0, 0), text, font=font)
    w, h = right - left, low - top
    box = (x, bottom - h - 2 * _LABEL_PAD, x + w + 2 * _LABEL_PAD, bottom)
    draw.rectangle(box, fill=(0, 0, 0))
    draw.text((x + _LABEL_PAD - left, bottom - h - _LABEL_PAD - top), text, fill=(255, 255, 255), font=font)
