"""Optional native accelerators for Watch Skill.

Import through :mod:`watch_skill.native`, which falls back to pure Python when
this package is absent.
"""
from watch_skill_native._native import __version__, cosine_scores, hamming_many

__all__ = ["__version__", "cosine_scores", "hamming_many"]
