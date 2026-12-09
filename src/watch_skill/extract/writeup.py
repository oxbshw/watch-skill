"""Write-ups for a purpose: how-to, SOP, PR description, or plain notes.

A model-written summary of a recording reads well and cannot be checked.
These are rendered from the same notes document as ``notes.md``: every step
is a real chapter boundary, every quote a real transcript line, every frame
a real kept frame, each with the second it came from. No model, no clock, same index in, same bytes out.

Each one also says what it is not. A how-to built from chapter boundaries is
not the author's own step list; a recording in a PR description is evidence
of what appeared on screen, never proof that the change works.
"""
from __future__ import annotations

from pathlib import Path

from watch_skill.errors import IndexError_
from watch_skill.extract.notes import (
    NotesDocument,
    NotesSection,
    build_notes,
    format_timestamp,
    render_notes,
)

KINDS = ("notes", "how-to", "sop", "pr-description")


def extract_writeup(
    video_id_or_source: str, kind: str = "notes", frames_relative_to: Path | None = None
) -> str:
    """The Markdown write-up of ``kind`` for an indexed video."""
    normalized = kind.strip().lower().replace("_", "-")
    if normalized not in KINDS:
        raise IndexError_(
            f"unknown write-up kind: {kind!r}",
            code="index.bad_writeup_kind",
            fix=f"pass one of: {', '.join(KINDS)}",
        )
    document = build_notes(video_id_or_source)
    if normalized == "notes":
        return render_notes(document, frames_relative_to=frames_relative_to)
    render = {"how-to": _how_to, "sop": _sop, "pr-description": _pr_description}[normalized]
    return "\n".join(render(document)).rstrip() + "\n"


def _t(seconds: float) -> str:
    return f"`{format_timestamp(seconds)}`"


def _step_lines(section: NotesSection, number: int) -> list[str]:
    lines = [f"{number}. **{section.title}** ({_t(section.start)}–{_t(section.end)})"]
    for item in section.on_screen_text[:2]:
        lines.append(f"   - On screen {_t(item['at'])}: {item['text']}")
    for quote in section.quotes[:1]:
        lines.append(f"   - Said {_t(quote['at'])}: “{quote['text']}”")
    for frame in section.frames[:1]:
        lines.append(f"   - Frame {_t(frame['at'])}: `{frame['path']}`")
    if not (section.on_screen_text or section.quotes or section.frames):
        lines.append("   - No speech, on-screen text or kept frame in this span.")
    return lines


def _steps(document: NotesDocument) -> list[str]:
    lines: list[str] = []
    for number, section in enumerate(document.sections, 1):
        lines += _step_lines(section, number)
    return lines or ["_The recording has no chapters to turn into steps._"]


def _limits(document: NotesDocument) -> list[str]:
    limits = [
        "- Steps are chapter boundaries detected in the recording, not a list its "
        "author wrote; check each against its frame and time before relying on it.",
    ]
    if not document.counts.get("transcript_segments"):
        limits.append("- There is no transcript, so no step carries narration.")
    if not document.counts.get("on_screen_text_blocks"):
        limits.append("- No on-screen text was read (OCR off or nothing legible).")
    if not document.counts.get("frames"):
        limits.append("- No frames were kept, so nothing here shows what was on screen.")
    return limits


def _header(document: NotesDocument, prefix: str) -> list[str]:
    return [
        f"# {prefix}{document.title}",
        "",
        f"Built from `{document.video_id}` ({format_timestamp(document.duration_seconds)}). "
        "Every line carries the time it came from; "
        f"`watch-skill ask {document.video_id} \"...\"` checks any of it.",
        "",
    ]


def _how_to(document: NotesDocument) -> list[str]:
    return [
        *_header(document, "How to: "),
        "## Steps",
        "",
        *_steps(document),
        "",
        "## What this does not cover",
        "",
        *_limits(document),
    ]


def _sop(document: NotesDocument) -> list[str]:
    purpose = (
        f"{document.claims[0]['text']} ({_t(document.claims[0]['at'])})"
        if document.claims and document.claims[0].get("at") is not None
        else "Not stated in the recording."
    )
    checks = [
        f"- After step {n}, the screen matches the frame at {_t(s.frames[0]['at'])}."
        for n, s in enumerate(document.sections, 1) if s.frames
    ] or ["- The recording kept no frames to check the steps against."]
    return [
        *_header(document, "SOP: "),
        "| | |",
        "|---|---|",
        f"| Source | {document.source} |",
        f"| Recorded length | {format_timestamp(document.duration_seconds)} |",
        f"| Steps | {len(document.sections)} |",
        "",
        "## Purpose",
        "",
        purpose,
        "",
        "## Procedure",
        "",
        *_steps(document),
        "",
        "## Checking each step",
        "",
        *checks,
        "",
        "## Limits of this SOP",
        "",
        *_limits(document),
    ]


def _pr_description(document: NotesDocument) -> list[str]:
    shown = [
        f"- {_t(s.start)} {s.title}" + (f" — frame `{s.frames[0]['path']}`" if s.frames else "")
        for s in document.sections
    ] or ["- The recording has no chapters."]
    said = [
        f"- {_t(q['at'])} “{q['text']}”"
        for s in document.sections for q in s.quotes[:1]
    ][:6]
    return [
        "## Summary",
        "",
        f"Recording `{document.video_id}` ({format_timestamp(document.duration_seconds)}) "
        f"walks through {len(document.sections)} part(s) of this change.",
        "",
        "## What the recording shows",
        "",
        *shown,
        "",
        *(["## What was said", "", *said, ""] if said else []),
        "## Verification",
        "",
        "- This recording is evidence of what appeared on screen, not proof that the "
        "change works. Proof needs a passing verification contract "
        "(`watch-skill verify`), attached separately.",
        f"- Ask the recording anything: `watch-skill ask {document.video_id} \"...\"`.",
    ]
