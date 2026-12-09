"""Import the perception stack's native extensions on the thread that serves.

The embedding stack has been warmed on the server's main thread since a first
numpy import inside a worker thread was found to deadlock. The perception stack
was not: ``watch_video`` runs the pipeline on a job thread, so OpenCV, the OCR
runtime and whisper loaded their extensions there for the first time. On
Windows one of those loads (SciPy's OpenBLAS, reached through
``imagehash.phash``) parked the job thread in ``create_module`` for 25 minutes
while the CLI, running the same code on its main thread, finished in seconds
(issue #53). The reporter's workaround was to import these modules before the
server read stdin; this makes that the product's behaviour.

The phash no longer needs SciPy at all (see :mod:`watch_skill.perceive.phash`),
so this list is the defence for the remaining extensions rather than the fix
for that one.
"""
from __future__ import annotations

import contextlib
import importlib
import importlib.util
import sys
import time

# The order the watch pipeline reaches them in, so a budget that runs out
# still covers the earliest -- and most often used -- steps.
PERCEPTION_MODULES = (
    "PIL.Image",
    "cv2",
    "scenedetect",
    "rapidocr",
    "faster_whisper",
)


def warm_perception_stack(budget_seconds: float | None = None) -> list[str]:
    """Import whichever perception modules are installed, within a time budget.

    Returns the modules it imported. Best-effort throughout: a module that is
    absent is skipped without being imported, one that fails to import is
    reported and skipped, and nothing here can stop a server from starting.
    Output goes to stderr because stdout is the stdio MCP channel.
    """
    if budget_seconds is None:
        from watch_skill.config import get_settings  # noqa: PLC0415

        budget_seconds = get_settings().warmup_budget_seconds
    if budget_seconds <= 0:
        return []
    deadline = time.monotonic() + budget_seconds
    imported: list[str] = []
    for name in PERCEPTION_MODULES:
        if time.monotonic() >= deadline:
            print(
                f"[watch-skill] perception warm-up stopped at its {budget_seconds:.0f}s "
                f"budget before {name}; the rest import on first use",
                file=sys.stderr,
            )
            break
        try:
            if importlib.util.find_spec(name.split(".")[0]) is None:
                continue
            with contextlib.redirect_stdout(sys.stderr):
                importlib.import_module(name)
        except Exception as exc:  # noqa: BLE001 - a warm-up never blocks serving
            print(f"[watch-skill] perception warm-up skipped {name} ({exc})", file=sys.stderr)
            continue
        imported.append(name)
    return imported
