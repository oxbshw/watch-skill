"""Time coverage: no stretch of the video goes unsampled by accident.

Scene candidates cluster where the cuts are. Spending the budget on them by
index left a fast-cut intro with twenty frames and a ten-minute static talk
after it with none, and nothing in the output said so. Here the window is cut
into slices half ``max_gap`` wide and each slice is guaranteed a sample, so no
two samples are more than ``max_gap`` apart. Whatever the budget still cannot
reach is reported as a gap rather than passed over in silence.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

Candidate = tuple[float, int, str]  # (timestamp, scene_id, reason)


@dataclass(frozen=True)
class CoverageGap:
    """A stretch with no sampled frame longer than the coverage interval."""

    start: float
    end: float
    unsampled_scene_cuts: int

    @property
    def seconds(self) -> float:
        return round(self.end - self.start, 3)

    def to_dict(self) -> dict[str, Any]:
        return {
            "start": self.start,
            "end": self.end,
            "seconds": self.seconds,
            "unsampled_scene_cuts": self.unsampled_scene_cuts,
        }


def slice_count(lo: float, hi: float, budget: int, max_gap: float) -> int:
    """Slices the budget can afford, each at most half ``max_gap`` wide.

    One sample anywhere in each half-width slice keeps neighbours within
    ``max_gap`` of each other; whole-width slices would allow twice that.
    """
    if max_gap <= 0 or hi <= lo or budget <= 0:
        return 0
    return max(1, min(budget, math.ceil((hi - lo) / (max_gap / 2))))


def ensure_coverage(
    candidates: list[Candidate],
    budget: int,
    lo: float,
    hi: float,
    max_gap: float,
    pinned: list[float],
    scene_for: Any,
) -> list[Candidate]:
    """At most ``budget`` candidates with a sample in every slice.

    A slice already holding a candidate or a pinned cue keeps what it has; an
    empty one gets a ``coverage`` sample at its centre. Over budget, the
    crowded slices give frames back first, so the dense regions still get
    more of the frames -- just never all of them.
    """
    slices = slice_count(lo, hi, budget, max_gap)
    if slices <= 1:
        return candidates
    width = (hi - lo) / slices

    def slice_of(ts: float) -> int:
        return min(max(int((ts - lo) / width), 0), slices - 1)

    groups: list[list[Candidate]] = [[] for _ in range(slices)]
    for cand in candidates:
        groups[slice_of(cand[0])].append(cand)
    pinned_slices = {slice_of(ts) for ts in pinned}
    for i, group in enumerate(groups):
        if not group and i not in pinned_slices:
            centre = round(lo + (i + 0.5) * width, 3)
            group.append((centre, scene_for(centre), "coverage"))

    quota = [0 if i in pinned_slices or not g else 1 for i, g in enumerate(groups)]
    spare = budget - sum(quota)
    while spare > 0:
        room = [(len(g) - q, -i) for i, (g, q) in enumerate(zip(groups, quota, strict=True))]
        best_room, neg_i = max(room)
        if best_room <= 0:
            break
        quota[-neg_i] += 1
        spare -= 1

    kept: list[Candidate] = []
    for group, q in zip(groups, quota, strict=True):
        kept += _even_pick(sorted(group), q)
    return sorted(kept)


def _even_pick(items: list[Candidate], n: int) -> list[Candidate]:
    if n <= 0:
        return []
    if n >= len(items):
        return items
    if n == 1:
        return [items[len(items) // 2]]
    return [items[round(i * (len(items) - 1) / (n - 1))] for i in range(n)]


def find_gaps(
    sampled: list[float],
    lo: float,
    hi: float,
    max_gap: float,
    scene_spans: list[tuple[float, float]],
) -> list[CoverageGap]:
    """Stretches longer than ``max_gap`` that no sampled frame looked at.

    ``sampled`` counts every frame that was extracted, including the ones
    dropped as near-duplicates: those were looked at and matched an earlier
    frame. A failed extraction is not in it, so its stretch shows up here.
    """
    if max_gap <= 0 or hi <= lo:
        return []
    points = sorted(t for t in sampled if lo <= t <= hi)
    edges = [lo, *points, hi]
    cuts = [start for start, _ in scene_spans]
    gaps: list[CoverageGap] = []
    for start, end in zip(edges, edges[1:], strict=False):
        if end - start > max_gap:
            unsampled = sum(1 for c in cuts if start < c < end)
            gaps.append(CoverageGap(round(start, 3), round(end, 3), unsampled))
    return gaps
