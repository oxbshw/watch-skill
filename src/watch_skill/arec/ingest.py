"""Import an AREC document or bundle into the index, from disk only.

After import, an `.arec` from any producer is asked,
searched and cited like a watched video. Identity is the document's bytes,
so editing the file makes the indexed copy stale, as it would for a video.

Nothing is fetched. Frames come only from relative paths inside the bundle,
checked not to escape it; a remote frame URL is kept as text and never
requested, so importing a document cannot make this machine call a server
the document names.
"""
from __future__ import annotations

import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from watch_skill.arec.read import ArecDocument, read_arec
from watch_skill.config import get_settings
from watch_skill.errors import AcquisitionError

_IMAGE_SUFFIXES = frozenset({".jpg", ".jpeg", ".png", ".webp"})
_DEFAULT_SEGMENT_SECONDS = 5.0


@dataclass
class ArecImport:
    video_id: str
    arec_path: Path
    title: str
    frames: int
    transcript_lines: int
    key_moments: int
    remote_frames_skipped: int
    capture_gaps: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "video_id": self.video_id,
            "arec_path": str(self.arec_path),
            "title": self.title,
            "frames": self.frames,
            "transcript_lines": self.transcript_lines,
            "key_moments": self.key_moments,
            "remote_frames_skipped": self.remote_frames_skipped,
            "capture_gaps": self.capture_gaps,
            "warnings": self.warnings,
        }


def locate(path: str | Path) -> Path:
    """The document a path names: the file itself, or a bundle's recording."""
    target = Path(path).expanduser()
    if target.is_dir():
        for name in ("recording.arec", "recording.md"):
            if (target / name).is_file():
                return (target / name).resolve()
        raise AcquisitionError(
            f"no recording.arec or recording.md in {target}",
            code="acquire.arec_not_found",
            fix="pass the .arec file itself, or the bundle directory that holds recording.arec",
        )
    if not target.is_file():
        raise AcquisitionError(
            f"no such file: {target}",
            code="acquire.arec_not_found",
            fix="check the path; import reads a local .arec file or bundle directory",
        )
    return target.resolve()


def import_arec(path: str | Path) -> ArecImport:
    """Read the document leniently and index what it holds."""
    from watch_skill.acquire.identify import arec_revision  # noqa: PLC0415
    from watch_skill.acquire.sources import SourceKind  # noqa: PLC0415
    from watch_skill.acquire.types import AcquireResult  # noqa: PLC0415
    from watch_skill.index.store import index_watch_result  # noqa: PLC0415
    from watch_skill.perceive.budget import parse_time  # noqa: PLC0415
    from watch_skill.perceive.types import Frame, PerceptionResult, VideoMetadata  # noqa: PLC0415
    from watch_skill.transcribe.types import Segment, Transcript  # noqa: PLC0415
    from watch_skill.watch import WatchResult  # noqa: PLC0415

    arec_path = locate(path)
    doc = read_arec(arec_path.read_bytes().decode("utf-8", errors="replace"))
    bundle = arec_path.parent

    staging = Path(tempfile.mkdtemp(prefix="arec-import-", dir=_staging_root()))
    try:
        frames: list[Frame] = []
        remote = 0
        for moment in doc.key_moments:
            local = _bundle_file(bundle, moment.get("frame_url"))
            if local is None:
                remote += 1 if _is_remote(moment.get("frame_url")) else 0
                continue
            copy = staging / f"moment_{len(frames):04d}{local.suffix.lower()}"
            shutil.copy2(local, copy)
            frames.append(Frame(
                index=len(frames), timestamp_seconds=moment["t_ms"] / 1000, path=copy,
                scene_id=len(frames), phash="", reason="arec-moment",
            ))

        segments = _segments(doc)
        duration = _duration(doc, segments, parse_time)
        metadata = VideoMetadata(duration_seconds=duration, width=None, height=None,
                                 fps=None, codec=None, has_audio=bool(doc.transcript))
        title = doc.title or arec_path.stem
        acquisition = AcquireResult(
            source=str(arec_path),
            kind=SourceKind.LOCAL_FILE,
            video_path=None,
            info={
                "title": title,
                "uploader": "AREC import",
                "duration": duration,
                "webpage_url": doc.header.get("watch_url") or doc.metadata.get("source"),
            },
            acquirer="arec",
        )
        acquisition.revision = arec_revision(arec_path, doc.spec_version, doc.profile)
        result = WatchResult(
            acquisition=acquisition,
            metadata=metadata,
            perception=PerceptionResult(source=str(arec_path), metadata=metadata,
                                        frames=frames) if frames else None,
            transcript=Transcript(segments=[Segment(s, e, t) for s, e, t in segments],
                                  source="arec"),
            work_dir=staging,
        )
        video_id = index_watch_result(result, describe_scenes=False)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return ArecImport(
        video_id=video_id, arec_path=arec_path, title=title, frames=len(frames),
        transcript_lines=len(doc.transcript), key_moments=len(doc.key_moments),
        remote_frames_skipped=remote, capture_gaps=doc.capture_gaps,
        warnings=doc.warnings,
    )


def _staging_root() -> Path:
    root = get_settings().data_dir / "tmp"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _is_remote(url: Any) -> bool:
    return isinstance(url, str) and "://" in url


def _bundle_file(bundle: Path, url: Any) -> Path | None:
    """A frame inside the bundle, or None. Absolute paths and anything that
    resolves outside the bundle are refused: the document does not get to
    choose which files on this machine are read."""
    if not isinstance(url, str) or not url or _is_remote(url):
        return None
    relative = Path(url)
    if relative.is_absolute() or relative.drive:
        return None
    candidate = (bundle / relative).resolve()
    if not candidate.is_relative_to(bundle.resolve()):
        return None
    if candidate.suffix.lower() not in _IMAGE_SUFFIXES or not candidate.is_file():
        return None
    return candidate


def _segments(doc: ArecDocument) -> list[tuple[float, float, str]]:
    """Speech lines, then key-moment captions, labelled so a caption is never
    mistaken for something that was said."""
    out: list[tuple[float, float, str]] = []
    lines = sorted(doc.transcript)
    for i, (start, text) in enumerate(lines):
        end = lines[i + 1][0] if i + 1 < len(lines) else start + _DEFAULT_SEGMENT_SECONDS
        out.append((start, max(end, start + 0.5), text))
    for moment in doc.key_moments:
        if moment.get("caption"):
            t = moment["t_ms"] / 1000
            out.append((t, t + 1.0, f"[key moment] {moment['caption']}"))
    return sorted(out)


def _duration(doc: ArecDocument, segments: list[tuple[float, float, str]], parse_time) -> float:
    stated = doc.metadata.get("duration", "")
    try:
        parsed = parse_time(stated) if stated else None
    except ValueError:
        parsed = None
    latest = max([end for _, end, _ in segments] + [m["t_ms"] / 1000 for m in doc.key_moments],
                 default=0.0)
    return max(parsed or 0.0, latest)
