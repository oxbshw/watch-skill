"""Servers import the perception stack on their own thread, and never wait forever.

Issue #53: ``watch_video`` over stdio MCP hung on Windows because its job
thread was the first to load a native extension. The embedding stack was
already warmed on the main thread; the perception stack was not. And because
the foreground call waited on the job with no limit, the hang surfaced as a
tool call that never returned and no error at all.
"""
from __future__ import annotations

import asyncio
import json
import threading
import types

import pytest

from watch_skill import native_imports
from watch_skill.config import reset_settings


def test_installed_modules_are_imported_and_absent_ones_skipped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    imported: list[str] = []
    monkeypatch.setattr(native_imports, "PERCEPTION_MODULES", ("present", "absent.sub"))
    monkeypatch.setattr(native_imports.importlib.util, "find_spec",
                        lambda name: object() if name == "present" else None)
    monkeypatch.setattr(native_imports.importlib, "import_module", imported.append)

    assert native_imports.warm_perception_stack(budget_seconds=30) == ["present"]
    assert imported == ["present"], "a module that is not installed must not be imported"


def test_a_failing_import_never_stops_the_warm_up(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(native_imports, "PERCEPTION_MODULES", ("broken", "fine"))
    monkeypatch.setattr(native_imports.importlib.util, "find_spec", lambda name: object())

    def import_module(name: str) -> None:
        if name == "broken":
            raise OSError("DLL load failed")

    monkeypatch.setattr(native_imports.importlib, "import_module", import_module)

    assert native_imports.warm_perception_stack(budget_seconds=30) == ["fine"]
    assert "broken" in capsys.readouterr().err


def test_a_spent_budget_stops_before_the_next_module(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    clock = iter([0.0, 0.0, 50.0, 50.0])
    monkeypatch.setattr(native_imports.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(native_imports, "PERCEPTION_MODULES", ("first", "second"))
    monkeypatch.setattr(native_imports.importlib.util, "find_spec", lambda name: object())
    monkeypatch.setattr(native_imports.importlib, "import_module", lambda name: None)

    assert native_imports.warm_perception_stack(budget_seconds=10) == ["first"]
    assert "budget" in capsys.readouterr().err


def test_a_zero_budget_skips_the_perception_warm_up(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(native_imports.importlib, "import_module",
                        lambda name: pytest.fail("nothing should be imported"))
    assert native_imports.warm_perception_stack(budget_seconds=0) == []


def test_the_shared_warm_up_covers_the_perception_stack_on_the_calling_thread(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Both threaded servers call warm_native_imports; it must reach perception too."""
    from watch_skill.index import embeddings

    threads: list[str] = []
    monkeypatch.setattr(embeddings, "import_native_stack", lambda: None)
    monkeypatch.setattr(native_imports, "warm_perception_stack",
                        lambda: threads.append(threading.current_thread().name))

    embeddings.warm_native_imports()

    assert threads == [threading.current_thread().name]


def test_a_foreground_watch_hands_back_a_job_that_overruns_its_wait(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastmcp import Client

    from watch_skill import jobs
    from watch_skill.surfaces.mcp import server

    stuck = types.SimpleNamespace(job_id="abc123", status="running",
                                  phase="hashing frames", progress=0.4)
    monkeypatch.setattr(jobs, "start_job", lambda kind, work: stuck)
    monkeypatch.setenv("WATCHSKILL_MCP_FOREGROUND_WAIT_SECONDS", "0.001")
    reset_settings()

    async def call() -> object:
        async with Client(server.mcp) as client:
            return await client.call_tool("watch_video", {"source": "clip.mp4"})

    result = asyncio.run(asyncio.wait_for(call(), timeout=60))

    body = json.loads(result.content[0].text)
    # A tool returning only text blocks arrives as one JSON array of them.
    payload = json.loads(body[0]) if isinstance(body, list) else body
    assert payload["status"] == "still_running"
    assert payload["job_id"] == "abc123"
    assert "get_status" in payload["next"]
