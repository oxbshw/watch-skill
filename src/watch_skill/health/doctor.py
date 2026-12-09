"""`watch-skill doctor` — preflight checks that fix what they can.

Design (inherited from the reference project's setup.py, then extended):
silent-on-success semantics for agents, structured results for machines,
and — unlike the reference, which only *prints* install commands on
Windows — an actual self-healing bootstrap: winget -> choco -> portable
binaries downloaded into a managed bin dir.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Literal

from watch_skill.config import get_settings
from watch_skill.errors import DependencyError
from watch_skill.health import binaries
from watch_skill.health.log import record_incident

Status = Literal["ok", "warn", "fail"]

YT_DLP_STALE_DAYS = 14
MIN_FREE_BYTES = 2 * 1024**3
_VERSION_DATE_RE = re.compile(r"(\d{4})\.(\d{2})\.(\d{2})")

# The oldest ffmpeg every command in this repository can run on.
#
# Set by one option. The benchmark frame extractor passes `-fps_mode:v
# passthrough`, which ffmpeg added in 5.1 (June 2022) as the per-stream
# replacement for the global `-vsync`: "vsync is applied to all output video
# streams but can be overridden for a stream by setting fps_mode. vsync is
# deprecated and will be removed in the future." It was removed, in ffmpeg 9,
# where `-vsync 0` now fails as "Unrecognized option 'vsync'" before decoding
# starts -- which is how the committed fixtures stopped being regenerable.
#
# So there is a floor and there is no ceiling, and the floor is worth naming:
# on a distribution still shipping 4.4 the extractor would fail with ffmpeg's
# own message about an option nobody typed, and the person reading it has no
# way to know which of the two spellings their build wants.
MIN_FFMPEG_VERSION = (5, 1)

# `ffmpeg version 9.0.1-full_build-www.gyan.dev`, `ffmpeg version n7.1`,
# `ffmpeg version 4.4.2-0ubuntu0.22.04.1`. A git build reports
# `ffmpeg version N-109621-g0c0f9b1a2e`, which carries no number at all -- and
# is by definition newer than any release, so it is not a failure to parse.
_FFMPEG_VERSION_RE = re.compile(r"^ffmpeg version n?(\d+)\.(\d+)")


@dataclass
class CheckResult:
    """Outcome of one doctor check."""

    name: str
    status: Status
    message: str
    fix_applied: str | None = None


@dataclass
class DoctorReport:
    """All check results plus an aggregate verdict."""

    checks: list[CheckResult] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(c.status != "fail" for c in self.checks)

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "checks": [
                {
                    "name": c.name,
                    "status": c.status,
                    "message": c.message,
                    "fix_applied": c.fix_applied,
                }
                for c in self.checks
            ],
        }


def _run(cmd: list[str], timeout: float = 120.0) -> subprocess.CompletedProcess[str]:
    """Run a command without a shell (space-safe paths), capturing text output.

    ``stdin`` is detached deliberately. Under the stdio MCP server the process
    stdin *is* the JSON-RPC channel, and a child that inherits it can block on
    (or steal bytes from) the protocol stream: `doctor` finished in 5.7s on the
    main thread and in 2.5s in a worker thread, but hung past 90s inside
    ``subprocess.communicate`` when the same call ran in a server whose stdio
    were pipes. A health check has no stdin to read.
    """
    return subprocess.run(
        cmd, capture_output=True, text=True, timeout=timeout,
        stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace",
    )


def check_python() -> CheckResult:
    """Python 3.11+ is required."""
    version = sys.version_info
    label = f"{version.major}.{version.minor}.{version.micro}"
    if version >= (3, 11):
        return CheckResult("python", "ok", f"Python {label}")
    return CheckResult(
        "python", "fail", f"Python {label} < 3.11 — install a newer Python"
    )


def _try_winget_ffmpeg() -> bool:
    if shutil.which("winget") is None:
        return False
    result = _run(
        [
            "winget", "install", "--id", "Gyan.FFmpeg", "-e",
            "--accept-source-agreements", "--accept-package-agreements",
            "--disable-interactivity",
        ],
        timeout=600.0,
    )
    return result.returncode == 0 and shutil.which("ffmpeg") is not None


def _try_choco_ffmpeg() -> bool:
    if shutil.which("choco") is None:
        return False
    result = _run(["choco", "install", "ffmpeg", "-y"], timeout=600.0)
    return result.returncode == 0 and shutil.which("ffmpeg") is not None


def ffmpeg_version(ffmpeg: str | Path) -> tuple[int, int] | None:
    """The (major, minor) this ffmpeg reports, or None when it does not report one.

    None is not a failure. A build from git says `N-109621-g0c0f9b1a2e` where
    the number goes, and such a build is ahead of every release -- refusing it
    for being unparseable would reject exactly the ffmpeg most likely to have
    the option being checked for.
    """
    try:
        result = _run([str(ffmpeg), "-version"], timeout=20.0)
    except (subprocess.TimeoutExpired, OSError):
        return None
    match = _FFMPEG_VERSION_RE.match(result.stdout.strip())
    if match is None:
        return None
    return (int(match.group(1)), int(match.group(2)))


def check_ffmpeg(fix: bool = True) -> CheckResult:
    """ffmpeg + ffprobe present and new enough; bootstrap via winget -> choco -> zip."""
    found = binaries.find_binary("ffmpeg")
    if found and binaries.find_binary("ffprobe"):
        version = ffmpeg_version(found)
        if version is not None and version < MIN_FFMPEG_VERSION:
            # A warning rather than a failure, because the number is honest
            # about its scope: acquiring, probing, clipping and transcribing
            # all work on 4.x. What does not is the benchmark frame extractor,
            # and saying "ffmpeg is broken" about a working ffmpeg would send
            # somebody to replace a dependency they did not need to touch.
            wanted = ".".join(str(part) for part in MIN_FFMPEG_VERSION)
            have = ".".join(str(part) for part in version)
            return CheckResult(
                "ffmpeg",
                "warn",
                f"ffmpeg {have} at {found}; the benchmark frame extractor needs "
                f"{wanted}+ for -fps_mode (the video and audio pipelines are "
                f"unaffected). Upgrade ffmpeg to regenerate fixtures.",
            )
        shown = ".".join(str(part) for part in version) if version is not None else "git build"
        return CheckResult("ffmpeg", "ok", f"ffmpeg {shown} at {found}")
    if not fix:
        return CheckResult(
            "ffmpeg", "fail", "ffmpeg/ffprobe not found (run doctor with fixes enabled)"
        )
    steps: list[tuple[str, Callable[[], bool]]] = [
        ("winget", _try_winget_ffmpeg),
        ("choco", _try_choco_ffmpeg),
    ]
    for label, attempt in steps:
        try:
            if attempt():
                record_incident("bootstrap", f"installed ffmpeg via {label}")
                return CheckResult("ffmpeg", "ok", f"installed via {label}", fix_applied=label)
        except (subprocess.TimeoutExpired, OSError):
            continue
    try:
        ffmpeg_path, _ = binaries.bootstrap_ffmpeg_portable()
        record_incident(
            "bootstrap", f"installed portable ffmpeg from {binaries.portable_ffmpeg_source()}"
        )
        return CheckResult(
            "ffmpeg", "ok", f"portable ffmpeg at {ffmpeg_path}", fix_applied="portable-zip"
        )
    except DependencyError as exc:
        return CheckResult("ffmpeg", "fail", str(exc))


def _playwright_cache_root() -> Path:
    """Default/custom Playwright browser cache for the current platform."""
    configured = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if configured and configured != "0":
        return Path(configured).expanduser()
    if configured == "0":
        import playwright

        return Path(playwright.__file__).parent / "driver" / "package" / ".local-browsers"
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "ms-playwright"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "ms-playwright"
    return Path.home() / ".cache" / "ms-playwright"


def _playwright_ffmpeg_installed() -> bool:
    root = _playwright_cache_root()
    return any(
        path.is_file()
        for folder in root.glob("ffmpeg-*")
        for path in folder.rglob("ffmpeg*")
    )


def check_playwright_recording(fix: bool = True) -> CheckResult:
    """Playwright's own recording ffmpeg is required even with system ffmpeg."""
    try:
        import playwright  # noqa: F401, PLC0415
    except ImportError:
        return CheckResult(
            "playwright-recording", "ok", "Playwright not installed — browser capture is optional"
        )
    if _playwright_ffmpeg_installed():
        return CheckResult("playwright-recording", "ok", "Playwright recording ffmpeg installed")
    if not fix:
        return CheckResult(
            "playwright-recording",
            "warn",
            "Playwright recording ffmpeg missing — browser capture cannot record video",
        )
    try:
        result = _run([sys.executable, "-m", "playwright", "install", "ffmpeg"], timeout=600.0)
    except (subprocess.TimeoutExpired, OSError) as exc:
        return CheckResult("playwright-recording", "warn", f"install failed: {exc}")
    if result.returncode == 0 and _playwright_ffmpeg_installed():
        return CheckResult(
            "playwright-recording",
            "ok",
            "installed Playwright recording ffmpeg",
            fix_applied="playwright-install-ffmpeg",
        )
    detail = (result.stderr or result.stdout or "unknown error").strip()[-300:]
    return CheckResult(
        "playwright-recording",
        "warn",
        f"Playwright recording ffmpeg missing ({detail}); run `playwright install ffmpeg`",
    )

def check_yt_dlp(fix: bool = True) -> CheckResult:
    """yt-dlp present; bootstrap the standalone binary when missing."""
    found = binaries.find_binary("yt-dlp")
    if found:
        return CheckResult("yt-dlp", "ok", f"yt-dlp at {found}")
    if not fix:
        return CheckResult(
            "yt-dlp", "fail", "yt-dlp not found (run doctor with fixes enabled)"
        )
    try:
        dest = binaries.bootstrap_yt_dlp()
        record_incident("bootstrap", f"downloaded yt-dlp to {dest}")
        return CheckResult("yt-dlp", "ok", f"downloaded to {dest}", fix_applied="download")
    except DependencyError as exc:
        return CheckResult("yt-dlp", "fail", str(exc))


def yt_dlp_version_date(version_text: str) -> date | None:
    """Parse a yt-dlp version string (YYYY.MM.DD...) into its release date."""
    match = _VERSION_DATE_RE.search(version_text)
    if match is None:
        return None
    try:
        return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return None


def update_yt_dlp(yt_dlp: Path) -> bool:
    """Self-update yt-dlp: `-U` for standalone binaries, pip for pip installs."""
    if yt_dlp.suffix.lower() in (".exe", "") and "site-packages" not in str(yt_dlp).lower():
        result = _run([str(yt_dlp), "-U"], timeout=300.0)
        ok = result.returncode == 0
    else:
        result = _run(
            [sys.executable, "-m", "pip", "install", "--upgrade", "yt-dlp"], timeout=300.0
        )
        ok = result.returncode == 0
    record_incident(
        "yt_dlp_update", "self-update attempted", success=ok, binary=str(yt_dlp)
    )
    return ok


def check_yt_dlp_freshness(fix: bool = True) -> CheckResult:
    """Warn when yt-dlp is older than 14 days (extractor breakage risk)."""
    yt_dlp = binaries.find_binary("yt-dlp")
    if yt_dlp is None:
        return CheckResult("yt-dlp-freshness", "warn", "skipped: yt-dlp not installed")
    try:
        result = _run([str(yt_dlp), "--version"], timeout=60.0)
    except (subprocess.TimeoutExpired, OSError) as exc:
        return CheckResult("yt-dlp-freshness", "warn", f"version probe failed: {exc}")
    released = yt_dlp_version_date(result.stdout.strip())
    if released is None:
        return CheckResult(
            "yt-dlp-freshness", "warn", f"unparseable version: {result.stdout.strip()!r}"
        )
    age_days = (datetime.now().date() - released).days
    if age_days <= YT_DLP_STALE_DAYS:
        return CheckResult(
            "yt-dlp-freshness", "ok", f"version {result.stdout.strip()} ({age_days}d old)"
        )
    if fix and update_yt_dlp(yt_dlp):
        return CheckResult(
            "yt-dlp-freshness", "ok",
            f"was {age_days}d old — self-updated", fix_applied="self-update",
        )
    return CheckResult(
        "yt-dlp-freshness", "warn",
        f"version {result.stdout.strip()} is {age_days}d old — extractors may be broken; "
        "update with `yt-dlp -U`",
    )


def check_disk_space() -> CheckResult:
    """At least 2 GiB free where downloads and the index live."""
    data_dir = get_settings().data_dir
    probe = data_dir if data_dir.exists() else data_dir.parent
    try:
        usage = shutil.disk_usage(probe)
    except OSError as exc:
        return CheckResult("disk-space", "warn", f"could not probe {probe}: {exc}")
    free_gib = usage.free / 1024**3
    if usage.free >= MIN_FREE_BYTES:
        return CheckResult("disk-space", "ok", f"{free_gib:.1f} GiB free at {probe}")
    return CheckResult(
        "disk-space", "warn", f"only {free_gib:.1f} GiB free at {probe} — downloads may fail"
    )


def check_js_runtime(fix: bool = True) -> CheckResult:
    """A JS runtime (deno) for yt-dlp's YouTube n-sig decryption.

    Without one, YouTube throttles downloads to a crawl (observed live:
    a 100 MB video taking 30+ minutes). Warn-level, not fail — every other
    source works fine without it.
    """
    if binaries.find_binary("deno"):
        return CheckResult("js-runtime", "ok", f"deno at {binaries.find_binary('deno')}")
    if not fix:
        return CheckResult(
            "js-runtime", "warn",
            "no deno found — YouTube downloads will be heavily throttled "
            "(fix: winget install DenoLand.Deno)",
        )
    try:
        path = binaries.bootstrap_deno()
        record_incident("bootstrap", "installed deno for yt-dlp YouTube extraction")
        return CheckResult("js-runtime", "ok", f"deno at {path}", fix_applied="bootstrap")
    except DependencyError:
        return CheckResult(
            "js-runtime", "warn",
            "could not bootstrap deno — YouTube downloads will be throttled "
            "(fix: winget install DenoLand.Deno, or place deno in the managed bin dir)",
        )


def check_gpu() -> CheckResult:
    """Detect an NVIDIA GPU (informational; whisper picks CPU/GPU automatically)."""
    if shutil.which("nvidia-smi") is None:
        return CheckResult("gpu", "ok", "no NVIDIA GPU detected — whisper will use CPU")
    try:
        result = _run(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"],
            timeout=30.0,
        )
        if result.returncode == 0 and result.stdout.strip():
            return CheckResult("gpu", "ok", f"GPU: {result.stdout.strip().splitlines()[0]}")
    except (subprocess.TimeoutExpired, OSError):
        pass
    return CheckResult("gpu", "ok", "nvidia-smi present but unresponsive — assuming CPU")


def check_ocr_models() -> CheckResult:
    """Report which per-script OCR models are cached (informational).

    Script models (Arabic, Cyrillic, Devanagari, Korean, …) auto-download on
    first use into ``<data_dir>/models/ocr/``; this check tells the user what
    is already local — useful before going offline.
    """
    models_dir = get_settings().data_dir / "models" / "ocr"
    if not models_dir.is_dir():
        return CheckResult(
            "ocr-models", "ok",
            "no script models cached yet — they auto-download on first use "
            "(default Latin/Chinese/Japanese model ships with the OCR extra)",
        )
    scripts = sorted(
        {
            match.group(1)
            for p in models_dir.rglob("*_rec_*.onnx")
            if (match := re.match(r"([a-z_]+?)_PP-OCR", p.name)) is not None
        }
    )
    if not scripts:
        return CheckResult(
            "ocr-models", "ok",
            "no script models cached yet — they auto-download on first use",
        )
    return CheckResult("ocr-models", "ok", f"cached script models: {', '.join(scripts)}")


def check_memory_headroom() -> CheckResult:
    """RAM + commit headroom, with a local-vision model recommendation.

    Local vision dies in exactly one way on small machines: the model (or
    its num_ctx-sized compute buffer) does not fit the commit limit at
    load time. Saying so BEFORE a pipeline fails beats an empty response
    mid-run. Thresholds come from measurements on the 8 GB reference
    machine: moondream needs ~2.5 GB of commit headroom at num_ctx 768;
    qwen2.5vl:3b needs ~5 GB resident."""
    total_gb, avail_gb, commit_free_gb = _memory_status()
    if total_gb <= 0:
        return CheckResult("memory", "warn", "could not probe system memory")
    recommended = "moondream (num_ctx 768)" if total_gb < 12 else "qwen2.5vl:3b"
    message = (
        f"{avail_gb:.1f} GiB RAM free of {total_gb:.0f}, "
        f"~{commit_free_gb:.1f} GiB commit headroom — recommended local vision: {recommended}"
    )
    if commit_free_gb < 1.0:
        return CheckResult(
            "memory", "warn",
            message + " — headroom is too tight to LOAD a local vision model "
            "right now; close something or let keep_alive reuse a resident one",
        )
    return CheckResult("memory", "ok", message)


def _memory_status() -> tuple[float, float, float]:
    """(total_ram_gb, available_ram_gb, commit_headroom_gb) — 0s on failure."""
    if sys.platform == "win32":
        import ctypes

        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_uint32), ("dwMemoryLoad", ctypes.c_uint32),
                ("ullTotalPhys", ctypes.c_uint64), ("ullAvailPhys", ctypes.c_uint64),
                ("ullTotalPageFile", ctypes.c_uint64), ("ullAvailPageFile", ctypes.c_uint64),
                ("ullTotalVirtual", ctypes.c_uint64), ("ullAvailVirtual", ctypes.c_uint64),
                ("ullAvailExtendedVirtual", ctypes.c_uint64),
            ]

        status = MEMORYSTATUSEX()
        status.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return (0.0, 0.0, 0.0)
        gib = 1024 ** 3
        return (
            status.ullTotalPhys / gib,
            status.ullAvailPhys / gib,
            status.ullAvailPageFile / gib,  # commit limit minus current commit
        )
    try:
        page = os.sysconf("SC_PAGE_SIZE")
        total = os.sysconf("SC_PHYS_PAGES") * page
        avail = os.sysconf("SC_AV_PHYS_PAGES") * page
        gib = 1024 ** 3
        return (total / gib, avail / gib, avail / gib)
    except (ValueError, OSError, AttributeError):
        return (0.0, 0.0, 0.0)


def check_local_vision(fix: bool = True) -> CheckResult:
    """Local vision server liveness; with ``fix``, a dead server gets ONE
    detached restart (never `ollama stop` — that killed it once)."""
    from watch_skill.vision.local_health import (
        _ollama_binary,
        forget_liveness,
        ollama_alive,
        restart_ollama_detached,
    )

    base = get_settings().ollama_base_url
    if _ollama_binary() is None:
        return CheckResult(
            "local-vision", "ok",
            "ollama not installed — local vision is optional (cloud providers "
            "or `watch-skill setup-vision --provider ollama` to add it)",
        )
    forget_liveness(base)
    if ollama_alive(base):
        return CheckResult("local-vision", "ok", f"ollama answering at {base}")
    if not fix:
        return CheckResult(
            "local-vision", "warn",
            f"ollama installed but not answering at {base} — start it: `ollama serve`",
        )
    if restart_ollama_detached():
        import time as _time

        deadline = _time.monotonic() + 20.0
        while _time.monotonic() < deadline:
            forget_liveness(base)
            if ollama_alive(base):
                return CheckResult(
                    "local-vision", "ok", f"ollama was down — restarted, answering at {base}",
                    fix_applied="restart-detached",
                )
            _time.sleep(1.0)
    return CheckResult(
        "local-vision", "warn",
        f"ollama would not come up at {base} — check RAM headroom (see the "
        "memory check) and start it yourself: `ollama serve`",
    )


def check_index_integrity(fix: bool = True) -> CheckResult:
    """Index self-repair for the failure classes this project has hit:
    stale WAL sidecar files, corrupted cached-answer rows (quarantined),
    and indexed videos whose frames directory vanished (reindex hint)."""
    import json as _json
    import sqlite3

    from watch_skill.index.db import connect

    settings = get_settings()
    if not settings.index_path.is_file():
        return CheckResult("index", "ok", "no index yet — nothing to repair")
    repairs: list[str] = []
    problems: list[str] = []
    try:
        conn = connect()
    except sqlite3.OperationalError as exc:
        return CheckResult(
            "index", "fail",
            f"index locked or unreadable ({exc}) — another watch-skill process "
            "(often a running MCP server) may hold it; close it and re-run",
        )
    try:
        # corrupted answer-cache rows: quarantine (delete — they are pure cache)
        bad_rows = [
            row["id"]
            for row in conn.execute("SELECT id, answer_json FROM answers").fetchall()
            if not _is_valid_json(row["answer_json"], _json)
        ]
        if bad_rows:
            if fix:
                with conn:
                    conn.executemany(
                        "DELETE FROM answers WHERE id = ?", [(i,) for i in bad_rows]
                    )
                repairs.append(f"quarantined {len(bad_rows)} corrupt cached answer(s)")
            else:
                problems.append(f"{len(bad_rows)} corrupt cached answer row(s)")
        # vanished frames dirs: the answer path degrades, but say so + the fix
        missing = [
            row["id"]
            for row in conn.execute("SELECT id, frames_dir FROM videos").fetchall()
            if row["frames_dir"] and not Path(row["frames_dir"]).is_dir()
        ]
        if missing:
            problems.append(
                f"{len(missing)} video(s) lost their frames dir — re-run "
                f"watch_video on them to restore frames (text answers still work)"
            )
        if fix:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")  # shrink stale WAL
    finally:
        conn.close()
    if problems:
        return CheckResult("index", "warn", "; ".join(problems + repairs))
    message = "; ".join(repairs) if repairs else "index healthy"
    return CheckResult("index", "ok", message, fix_applied="repairs" if repairs else None)


def _is_valid_json(blob: str, json_mod) -> bool:
    try:
        json_mod.loads(blob)
        return True
    except (ValueError, TypeError):
        return False


def check_model_files(fix: bool = True) -> CheckResult:
    """Zero-byte / truncated ONNX model files (a killed download leaves
    them behind) — deleting them is the repair; they re-download on use."""
    models_dir = get_settings().data_dir / "models"
    if not models_dir.is_dir():
        return CheckResult("model-files", "ok", "no local model cache yet")
    corrupt = [p for p in models_dir.rglob("*.onnx") if p.stat().st_size < 1024]
    if not corrupt:
        return CheckResult("model-files", "ok", "cached model files look intact")
    if fix:
        for path in corrupt:
            path.unlink(missing_ok=True)
        return CheckResult(
            "model-files", "ok",
            f"deleted {len(corrupt)} truncated model file(s) — they re-download on next use",
            fix_applied="delete-truncated",
        )
    return CheckResult(
        "model-files", "warn",
        f"{len(corrupt)} truncated model file(s): delete them and they re-download",
    )


def check_api_keys() -> CheckResult:
    """Report which provider keys are configured (informational, never values)."""
    settings = get_settings()
    present = [
        name
        for name, key in (
            ("anthropic", settings.anthropic_api_key),
            ("openai", settings.openai_api_key),
            ("gemini", settings.gemini_api_key),
            ("groq", settings.groq_api_key),
            ("openrouter", settings.openrouter_api_key),
        )
        if key is not None and key.get_secret_value().strip()
    ]
    if present:
        return CheckResult("api-keys", "ok", f"configured: {', '.join(present)}")
    return CheckResult(
        "api-keys", "ok",
        "no cloud API keys configured — local-only mode (captions + local whisper)",
    )


def check_answer_model() -> CheckResult:
    """Which model will write answers, said before anyone asks a question.

    Answering from retrieval alone is a working mode, not a failure, so this
    is never more than informational; what it adds is the one command that
    would make answers model-written without a key.
    """
    from watch_skill.health.vision_setup import recommend_ollama_model  # noqa: PLC0415
    from watch_skill.vision.resolve import resolve_tier  # noqa: PLC0415

    resolved = resolve_tier("strong")
    if resolved.local_fallback:
        return CheckResult(
            "answer-model", "ok",
            f"no key for the configured provider — answers use {resolved.model} "
            "from the local Ollama, free and on this machine",
        )
    from watch_skill.vision.resolve import has_key  # noqa: PLC0415

    if has_key(resolved.provider):
        return CheckResult(
            "answer-model", "ok", f"answers use {resolved.provider}:{resolved.model}",
        )
    return CheckResult(
        "answer-model", "ok",
        "no answer model: questions are answered from transcript, OCR and frame "
        "retrieval alone, which is enough inside an agent that reads the frames "
        "itself. For model-written answers with no key, install Ollama and run "
        f"`ollama pull {recommend_ollama_model()}`",
    )


# Optional tiers, the import that proves each one, and what you lose without
# it. Keeping this table here means a light install can explain itself
# instead of failing later with a raw ModuleNotFoundError.
_FEATURE_TIERS: tuple[tuple[str, str, str], ...] = (
    ("perceive", "cv2", "scene detection and frame extraction"),
    ("index", "fastembed", "semantic search and cross-video memory"),
    ("mcp", "fastmcp", "the MCP server (`watch-skill serve`)"),
    ("ocr", "rapidocr", "reading on-screen text"),
    ("whisper", "faster_whisper", "local transcription when captions are absent"),
    ("loop", "playwright", "THE LOOP: browser capture and verification"),
    ("api", "fastapi", "the REST surface (`watch-skill api`)"),
)


def check_features() -> CheckResult:
    """Report which optional tiers are installed, and how to add the rest."""
    import importlib.util

    missing = [
        (extra, why)
        for extra, module, why in _FEATURE_TIERS
        if importlib.util.find_spec(module) is None
    ]
    if not missing:
        return CheckResult("features", "ok", "all optional tiers installed")

    names = ", ".join(extra for extra, _ in missing)
    detail = "; ".join(f"{extra}: {why}" for extra, why in missing)
    # The standard tier is the one that makes `watch` work at all; anything
    # beyond that is a genuine choice, so this warns rather than fails.
    core_missing = [e for e, _ in missing if e in ("perceive", "index", "mcp")]
    status: Status = "warn" if core_missing else "ok"
    return CheckResult(
        "features",
        status,
        f"not installed — {detail}. Add with: "
        f'pip install "watch-skill[{names}]"',
    )


def _try_winget_tesseract() -> bool:
    if shutil.which("winget") is None:
        return False
    result = _run(
        [
            "winget", "install", "--id", "UB-Mannheim.TesseractOCR", "-e",
            "--accept-source-agreements", "--accept-package-agreements",
            "--disable-interactivity",
        ],
        timeout=900.0,
    )
    if result.returncode != 0:
        return False
    from watch_skill.perceive import ocr_backends  # noqa: PLC0415

    try:
        ocr_backends._tesseract_binary()
    except Exception:
        return False
    return True


def check_ocr_gap_scripts(fix: bool = True) -> CheckResult:
    """Lao, Khmer, Myanmar and Tibetan: RapidOCR reads them at 0%.

    tesseract is the documented fallback for that family, and it was the one
    external dependency the project told users to install by hand. The
    language files are data and are fetched on demand wherever we run; the
    binary still needs a package manager off Windows.
    """
    from watch_skill.perceive.ocr_backends import RAPIDOCR_GAP

    scripts = ", ".join(sorted(RAPIDOCR_GAP))
    try:
        from watch_skill.perceive import ocr_backends  # noqa: PLC0415

        ocr_backends._tesseract_binary()
    except Exception:
        if fix and sys.platform == "win32":
            try:
                if _try_winget_tesseract():
                    record_incident("bootstrap", "installed tesseract via winget")
                    return CheckResult(
                        "ocr-gap-scripts", "ok", "installed tesseract via winget",
                        fix_applied="winget",
                    )
            except (subprocess.TimeoutExpired, OSError):
                pass
        hint = {
            "win32": "winget install UB-Mannheim.TesseractOCR",
            "darwin": "brew install tesseract",
        }.get(sys.platform, "apt install tesseract-ocr  (or dnf/pacman)")
        # A warning, not a failure: these scripts are a minority of videos and
        # everything else still works without it.
        return CheckResult(
            "ocr-gap-scripts", "warn",
            f"tesseract not installed — {scripts} will read as empty. Install "
            f"it with: {hint}. Language files download themselves once it is "
            "there.",
        )
    return CheckResult(
        "ocr-gap-scripts", "ok",
        f"tesseract available for {scripts}; language files fetch on demand",
    )


def check_whisper_decode() -> CheckResult:
    """Decode a real clip through the path local whisper uses.

    "faster-whisper is importable" said nothing about whether it could read
    audio: on Windows with PyAV 19 every decode raised, and this report stayed
    green until the first uncaptioned video came back without a transcript.
    So the probe runs the decoder for real, on a second of silence built in
    memory. It only looks the whisper package up rather than importing it:
    `doctor` also runs as an MCP tool on a worker thread, which is exactly
    where a first native import can deadlock.
    """
    import importlib.util  # noqa: PLC0415
    import tempfile  # noqa: PLC0415

    if importlib.util.find_spec("faster_whisper") is None:
        return CheckResult(
            "whisper-decode", "ok",
            "whisper extra not installed — videos without captions need it "
            '(pip install "watch-skill[whisper]") or cloud STT',
        )
    from watch_skill.errors import TranscriptionError  # noqa: PLC0415
    from watch_skill.transcribe.pcm import SAMPLE_RATE, decode_audio, silent_wav  # noqa: PLC0415

    with tempfile.TemporaryDirectory(prefix="watch-skill-probe-") as scratch:
        probe = Path(scratch) / "probe.wav"
        probe.write_bytes(silent_wav(1.0))
        try:
            samples = decode_audio(probe)
        except TranscriptionError as exc:
            return CheckResult(
                "whisper-decode", "warn",
                f"local whisper cannot decode audio: {exc} — {exc.fix}",
            )
    if abs(len(samples) - SAMPLE_RATE) > SAMPLE_RATE // 10:
        return CheckResult(
            "whisper-decode", "warn",
            f"local whisper decode returned {len(samples)} samples for a one-second "
            f"clip (expected about {SAMPLE_RATE}) — run `watch-skill doctor` after "
            "updating ffmpeg",
        )
    return CheckResult("whisper-decode", "ok", "local whisper decodes audio through ffmpeg")


def run_doctor(fix: bool = True) -> DoctorReport:
    """Run every check; when ``fix`` is set, remediate what we can en route."""
    report = DoctorReport()
    report.checks.append(check_python())
    report.checks.append(check_features())
    report.checks.append(check_ffmpeg(fix=fix))
    report.checks.append(check_playwright_recording(fix=fix))
    report.checks.append(check_yt_dlp(fix=fix))
    report.checks.append(check_yt_dlp_freshness(fix=fix))
    report.checks.append(check_js_runtime(fix=fix))
    report.checks.append(check_disk_space())
    report.checks.append(check_memory_headroom())
    report.checks.append(check_gpu())
    report.checks.append(check_ocr_models())
    report.checks.append(check_ocr_gap_scripts(fix=fix))
    report.checks.append(check_model_files(fix=fix))
    report.checks.append(check_whisper_decode())
    report.checks.append(check_index_integrity(fix=fix))
    report.checks.append(check_local_vision(fix=fix))
    report.checks.append(check_api_keys())
    report.checks.append(check_answer_model())
    return report
