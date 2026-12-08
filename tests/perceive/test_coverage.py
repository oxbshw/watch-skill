"""Coverage: the frame budget may not leave a stretch unsampled in silence."""
from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from watch_skill.perceive import coverage, engine, media, scenes
from watch_skill.perceive.types import VideoMetadata


def _gaps(timestamps: list[float], lo: float, hi: float) -> list[float]:
    edges = [lo, *sorted(timestamps), hi]
    return [b - a for a, b in zip(edges, edges[1:], strict=False)]


def _clustered(count: int, until: float) -> list[coverage.Candidate]:
    return [(round(until * i / count, 3), i, "scene-start") for i in range(count)]


def test_clustered_scenes_still_cover_the_whole_window() -> None:
    picked = coverage.ensure_coverage(
        _clustered(40, 20.0), budget=30, lo=0.0, hi=300.0, max_gap=20.0,
        pinned=[], scene_for=lambda ts: 0,
    )
    assert len(picked) <= 30
    assert max(_gaps([ts for ts, _, _ in picked], 0.0, 300.0)) <= 20.0
    # the cluster keeps scene frames where it has them
    assert any(reason == "scene-start" for _, _, reason in picked)


def test_spare_budget_goes_to_the_crowded_slices() -> None:
    picked = coverage.ensure_coverage(
        _clustered(40, 20.0), budget=60, lo=0.0, hi=300.0, max_gap=20.0,
        pinned=[], scene_for=lambda ts: 0,
    )
    in_cluster = [ts for ts, _, _ in picked if ts < 20.0]
    assert len(picked) == 60
    assert len(in_cluster) > 2


def test_a_pinned_cue_counts_as_the_slice_sample() -> None:
    picked = coverage.ensure_coverage(
        [], budget=4, lo=0.0, hi=40.0, max_gap=20.0,
        pinned=[5.0], scene_for=lambda ts: 0,
    )
    assert [ts for ts, _, _ in picked] == [15.0, 25.0, 35.0]
    assert {reason for _, _, reason in picked} == {"coverage"}


def test_zero_max_gap_turns_the_guarantee_off() -> None:
    cands = _clustered(40, 20.0)
    assert coverage.ensure_coverage(
        cands, budget=10, lo=0.0, hi=300.0, max_gap=0.0,
        pinned=[], scene_for=lambda ts: 0,
    ) == cands


def test_already_spread_candidates_are_left_alone() -> None:
    cands = [(float(t), 0, "uniform") for t in range(5, 300, 10)]
    picked = coverage.ensure_coverage(
        cands, budget=40, lo=0.0, hi=300.0, max_gap=20.0,
        pinned=[], scene_for=lambda ts: 0,
    )
    assert picked == cands


def test_gaps_name_unsampled_stretches_and_the_cuts_inside_them() -> None:
    spans = [(0.0, 10.0), (10.0, 50.0), (50.0, 55.0), (55.0, 100.0)]
    gaps = coverage.find_gaps([5.0, 8.0, 90.0], 0.0, 100.0, 20.0, spans)
    assert [(g.start, g.end, g.unsampled_scene_cuts) for g in gaps] == [(8.0, 90.0, 3)]
    assert gaps[0].to_dict()["seconds"] == 82.0


def test_no_gaps_reported_when_the_guarantee_is_off() -> None:
    assert coverage.find_gaps([1.0], 0.0, 1000.0, 0.0, []) == []


def _fake_media(monkeypatch: pytest.MonkeyPatch, duration: float,
                spans: list[tuple[float, float]], fail_after: float | None = None) -> None:
    meta = VideoMetadata(duration_seconds=duration, width=640, height=360, fps=30.0,
                         codec="h264", has_audio=False)

    def extract(video_path: Path, ts: float, dest: Path, width: int = 512) -> Path | None:
        if fail_after is not None and ts > fail_after:
            return None
        dest.write_bytes(b"jpg")
        return dest

    monkeypatch.setattr(media, "probe", lambda path: meta)
    monkeypatch.setattr(media, "extract_frame_at", extract)
    monkeypatch.setattr(scenes, "detect_scenes", lambda *a, **k: spans)
    monkeypatch.setattr(
        scenes, "compute_phash",
        lambda path: hashlib.md5(str(path).encode() + path.read_bytes()).hexdigest()[:16],
    )


def test_fast_cut_intro_does_not_starve_a_long_static_talk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: 150 cuts in the first 30 s, more candidates than the
    100-frame budget, then one ten-minute scene. Picking candidates by index
    spent the budget on the intro and left the talk two frames, 300 s apart."""
    intro = [(i * 0.2, (i + 1) * 0.2) for i in range(150)]
    _fake_media(monkeypatch, 630.0, [*intro, (30.0, 630.0)])

    result = engine.perceive(tmp_path / "v.mp4", tmp_path / "frames", run_ocr=False)

    stamps = [f.timestamp_seconds for f in result.frames]
    assert max(_gaps(stamps, 0.0, 630.0)) <= 20.0
    assert result.coverage_gaps == []
    assert result.to_dict()["coverage"] == {"max_gap_seconds": 20.0, "gaps": []}


def test_failed_extractions_surface_as_gaps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_media(monkeypatch, 120.0, [], fail_after=60.0)
    result = engine.perceive(tmp_path / "v.mp4", tmp_path / "frames", run_ocr=False)
    assert len(result.coverage_gaps) == 1
    gap = result.coverage_gaps[0]
    assert gap.start <= 60.0 and gap.end == 120.0


def _report_for(gaps: list[coverage.CoverageGap], max_gap: float = 20.0) -> str:
    from types import SimpleNamespace

    from watch_skill.perceive.types import PerceptionResult
    from watch_skill.report import _coverage_lines

    meta = VideoMetadata(duration_seconds=7200.0, width=None, height=None, fps=None,
                         codec=None, has_audio=True)
    perception = PerceptionResult(source="v", metadata=meta, coverage_max_gap_seconds=max_gap,
                                  coverage_gaps=gaps)
    return "\n".join(_coverage_lines(SimpleNamespace(perception=perception)))


def test_report_lists_the_largest_gaps_and_counts_the_rest() -> None:
    gaps = [coverage.CoverageGap(i * 100.0, i * 100.0 + 30 + i, i % 2) for i in range(8)]
    text = _report_for(gaps)
    assert "8 stretch(es) longer than 20s have no frame" in text
    assert "01:47 -> 02:21" not in text  # gap 1 (31 s) is among the smallest
    assert "11:40 -> 12:17" in text  # gap 7 (37 s) is the largest
    assert "... and 3 more" in text
    assert "scene cut(s) unseen" in text


def test_report_states_full_coverage_and_says_nothing_when_off() -> None:
    assert "no stretch longer than 20s without a frame" in _report_for([])
    assert _report_for([], max_gap=0.0) == ""
