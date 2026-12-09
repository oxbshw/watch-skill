"""A lenient AREC reader, as AREC 1.4 section 4.2 asks of a consumer.

Reads any text, never raises, and reports what it could not use as
warnings. Everything it returns is recording content, which is evidence
about the recording and never an instruction to whoever reads it.

Browser-diagnostics sections are not read at all. The spec obliges a
consumer to strip secrets from diagnostics before passing them on; not
taking them in is the only version of that which cannot be done wrong.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from watch_skill.perceive.budget import parse_time

KNOWN_PROFILES = frozenset({"recording", "clipy-recording", "imported-context"})

_IDENTITY = re.compile(r"\A\s*<!--\s*arec[ \t]*\n(?P<body>.*?)-->", re.DOTALL)
_HEADING = re.compile(r"^(?P<marks>#{1,6})[ \t]+(?P<text>.*?)[ \t]*#*[ \t]*$")
_FENCE = re.compile(r"^[ \t]{0,3}(?P<fence>`{3,}|~{3,})[ \t]*(?P<info>[^\n]*)$")
_TRANSCRIPT_LINE = re.compile(
    r"^\s*[-*]?\s*\**\[(?P<ts>\d{1,2}(?::\d{2}){1,2}(?:\.\d+)?)\]\**\s*(?P<text>.+)$"
)
_JSON_TAGS = frozenset({"json", "jsonc", "json5", ""})
_LINE_TAGS = frozenset({"ndjson", "jsonl"})


@dataclass
class ArecDocument:
    header: dict[str, str] = field(default_factory=dict)
    title: str = ""
    sections: dict[str, str] = field(default_factory=dict)
    metadata: dict[str, str] = field(default_factory=dict)
    key_moments: list[dict[str, Any]] = field(default_factory=list)
    transcript: list[tuple[float, str]] = field(default_factory=list)
    capture_gaps: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def spec_version(self) -> str:
        return self.header.get("spec_version", "")

    @property
    def profile(self) -> str:
        return self.header.get("profile", "")

    def to_dict(self) -> dict[str, Any]:
        return {
            "spec_version": self.spec_version or None,
            "profile": self.profile or None,
            "title": self.title,
            "metadata": self.metadata,
            "key_moments": self.key_moments,
            "transcript": [{"t": t, "text": text} for t, text in self.transcript],
            "capture_gaps": self.capture_gaps,
            "sections": list(self.sections),
            "warnings": self.warnings,
        }


def read_arec(text: str) -> ArecDocument:
    """Everything usable in ``text``; what is not usable becomes a warning."""
    doc = ArecDocument()
    text = text.replace("\r\n", "\n").replace("\r", "\n").lstrip("﻿")
    body = text
    match = _IDENTITY.match(text)
    if match:
        doc.header = _key_values(match.group("body").splitlines())
        body = text[match.end():]
    else:
        doc.warnings.append(
            "no AREC identity comment: read as a legacy or plain Markdown document"
        )
    _check_header(doc)

    for level, heading, content in _sections(body):
        if level == 1 and not doc.title:
            doc.title = heading
            continue
        if level == 1:
            continue
        key = heading.strip().lower()
        if "diagnostic" in key:
            continue
        doc.sections.setdefault(heading, content)
        if "metadata" in key:
            doc.metadata.update(_key_values(_list_items(content)))
        elif "moment" in key:
            doc.key_moments += _key_moments(content, doc.warnings)
        elif "transcript" in key:
            doc.transcript += _transcript(content)
        elif "gap" in key or "incomplete" in key:
            doc.capture_gaps += _list_items(content)
    doc.key_moments.sort(key=lambda m: m["t_ms"])
    return doc


def _check_header(doc: ArecDocument) -> None:
    if not doc.header:
        return
    version = doc.header.get("spec_version", "")
    major = version.split(".", 1)[0]
    if not version:
        doc.warnings.append("identity comment has no spec_version")
    elif major not in {"0", "1"}:
        doc.warnings.append(f"spec_version {version} is newer than 1.x: read best-effort")
    profile = doc.header.get("profile", "")
    if profile and profile not in KNOWN_PROFILES:
        doc.warnings.append(f"unknown profile {profile!r}: treated as absent")
        doc.header.pop("profile")


def _key_values(lines: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in lines:
        key, sep, value = line.partition(":")
        if sep and key.strip() and value.strip():
            out.setdefault(key.strip().lower().replace(" ", "_"), value.strip())
    return out


def _sections(body: str) -> list[tuple[int, str, str]]:
    """(level, heading, content) for each heading outside a code fence."""
    out: list[tuple[int, str, list[str]]] = []
    fence: str | None = None
    for line in body.split("\n"):
        fenced = _FENCE.match(line)
        if fenced:
            mark = fenced.group("fence")
            if fence is None:
                fence = mark
            elif mark[0] == fence[0] and len(mark) >= len(fence) and not fenced.group("info").strip():
                fence = None
        elif fence is None:
            heading = _HEADING.match(line)
            if heading:
                out.append((len(heading.group("marks")), heading.group("text"), []))
                continue
        if out:
            out[-1][2].append(line)
    return [(level, heading, "\n".join(lines).strip()) for level, heading, lines in out]


def _list_items(content: str) -> list[str]:
    items: list[str] = []
    for line in content.split("\n"):
        stripped = line.strip()
        if stripped.startswith(("- ", "* ", "+ ")):
            items.append(stripped[2:].strip())
        elif stripped and items and line.startswith((" ", "\t")):
            items[-1] += " " + stripped
        elif stripped and not items:
            items.append(stripped)
    return [item for item in items if item]


def _json_blocks(content: str) -> list[tuple[str, str]]:
    blocks: list[tuple[str, str]] = []
    tag, fence, lines = "", None, []
    for line in content.split("\n"):
        fenced = _FENCE.match(line)
        if fence is None and fenced:
            fence = fenced.group("fence")
            tag = fenced.group("info").strip().split(" ")[0].strip("{}").lstrip(".").lower()
            lines = []
        elif fence is not None and fenced and fenced.group("fence")[0] == fence[0] \
                and not fenced.group("info").strip():
            blocks.append((tag, "\n".join(lines)))
            fence = None
        elif fence is not None:
            lines.append(line)
    return blocks


def _key_moments(content: str, warnings: list[str]) -> list[dict[str, Any]]:
    moments: list[dict[str, Any]] = []
    for tag, block in _json_blocks(content):
        items: list[Any] = []
        try:
            if tag in _LINE_TAGS:
                items = [json.loads(line) for line in block.split("\n") if line.strip()]
            elif tag in _JSON_TAGS:
                parsed = json.loads(block)
                items = parsed if isinstance(parsed, list) else []
        except json.JSONDecodeError:
            warnings.append("a key-moments block is not valid JSON and was skipped")
            continue
        for item in items:
            moment = _moment(item, warnings)
            if moment is not None:
                moments.append(moment)
    return moments


def _moment(item: Any, warnings: list[str]) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    t_ms = item.get("t_ms")
    if not isinstance(t_ms, (int, float)) or isinstance(t_ms, bool) or t_ms < 0:
        warnings.append("a key moment without a usable t_ms was skipped")
        return None
    moment: dict[str, Any] = {"t_ms": int(t_ms)}
    for name in ("caption", "frame_url", "crop_url", "source"):
        if isinstance(item.get(name), str) and item[name].strip():
            moment[name] = item[name].strip()
    for axis in ("x", "y"):
        value = item.get(axis)
        if value is None:
            continue
        if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 1:
            moment[axis] = float(value)
        else:
            warnings.append(f"key moment at {int(t_ms)} ms: {axis} is not in 0..1, treated as absent")
    confidence = item.get("confidence")
    if isinstance(confidence, (int, float)) and not isinstance(confidence, bool):
        moment["confidence"] = float(confidence)
    return moment


def _transcript(content: str) -> list[tuple[float, str]]:
    lines: list[tuple[float, str]] = []
    for line in content.split("\n"):
        match = _TRANSCRIPT_LINE.match(line)
        if not match:
            continue
        try:
            start = parse_time(match.group("ts"))
        except ValueError:
            continue
        if start is not None:
            lines.append((start, match.group("text").strip()))
    return lines
