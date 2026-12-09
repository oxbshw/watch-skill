"""AREC 1.4: what we write conforms, what we read is read leniently and safely."""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
from pathlib import Path

import pytest

from watch_skill.arec import export_arec, import_arec, read_arec
from watch_skill.arec.write import _public_source
from watch_skill.errors import AcquisitionError, WatchSkillError

FIXTURES = Path(__file__).parent / "fixtures"


def _fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


# --- reading ------------------------------------------------------------------

@pytest.mark.parametrize("name", sorted(p.name for p in FIXTURES.glob("*.arec")))
def test_every_fixture_is_read_without_raising(name: str) -> None:
    doc = read_arec(_fixture(name))
    assert doc.title
    assert isinstance(doc.to_dict(), dict)


def test_a_hosted_recording_yields_moments_transcript_and_gaps() -> None:
    doc = read_arec(_fixture("valid_minimal-hosted.arec"))
    assert (doc.spec_version, doc.profile) == ("1.4", "recording")
    assert doc.key_moments == [{
        "t_ms": 6000, "caption": "clicks Export CSV",
        "frame_url": "https://cdn.example/6000.jpg", "source": "click",
        "x": 0.81, "y": 0.27, "confidence": 0.94,
    }]
    assert doc.transcript == [(6.0, "Clicking Export CSV now.")]
    assert doc.capture_gaps and not doc.warnings


def test_the_1_3_profile_name_is_the_same_profile() -> None:
    assert read_arec(_fixture("valid_profile-name-1.3.arec")).profile == "clipy-recording"
    assert not read_arec(_fixture("valid_profile-name-1.3.arec")).warnings


def test_bad_values_become_warnings_and_absent_fields() -> None:
    pointer = read_arec(_fixture("invalid_pointer-out-of-range.arec"))
    assert pointer.key_moments and "x" not in pointer.key_moments[0]
    assert any("not in 0..1" in w for w in pointer.warnings)
    unknown = read_arec(_fixture("invalid_unknown-profile.arec"))
    assert unknown.profile == "" and any("unknown profile" in w for w in unknown.warnings)
    legacy = read_arec(_fixture("invalid_missing-identity-comment.arec"))
    assert legacy.header == {} and any("identity comment" in w for w in legacy.warnings)


@pytest.mark.parametrize("name", ["invalid_diagnostics-leak-cookies.arec",
                                  "invalid_diagnostics-raw-query-value.arec"])
def test_diagnostics_are_never_taken_in(name: str) -> None:
    """The spec makes a consumer strip secrets from diagnostics before passing
    them on. Not reading them at all is the version that cannot be got wrong."""
    doc = read_arec(_fixture(name))
    dumped = json.dumps(doc.to_dict())
    assert "diagnostic" not in dumped.lower()
    assert "abc123" not in dumped and "sk-live" not in dumped


def test_headings_inside_code_fences_are_not_sections() -> None:
    text = "<!-- arec\nspec_version: 1.4\nprofile: recording\n-->\n\n# T\n\n## Transcript\n" \
           "```\n## Not a heading\n```\n[00:01] hello\n"
    doc = read_arec(text)
    assert list(doc.sections) == ["Transcript"]
    assert doc.transcript == [(1.0, "hello")]


# --- writing ------------------------------------------------------------------

@pytest.fixture()
def indexed(sample_video: Path, tmp_path: Path) -> str:
    pytest.importorskip("scenedetect", reason="perceive extra not installed")
    from watch_skill.index.store import index_watch_result
    from watch_skill.watch import watch

    result = watch(str(sample_video), out_dir=tmp_path / "work", run_ocr=False,
                   allow_local_whisper=False, allow_cloud_stt=False)
    return index_watch_result(result, describe_scenes=False)


def _sections(text: str) -> dict[str, str]:
    parts = re.split(r"^## (.+)$", text, flags=re.MULTILINE)
    return {parts[i].strip(): parts[i + 1] for i in range(1, len(parts) - 1, 2)}


def test_the_exported_bundle_meets_the_producer_rules(indexed: str, tmp_path: Path) -> None:
    out = export_arec(indexed, out_dir=tmp_path / "bundle")
    bundle = out.bundle_dir
    text = out.arec_path.read_text(encoding="utf-8")

    assert text.startswith("<!-- arec\nspec_version: 1.4\nprofile: imported-context\n-->")
    assert len(re.findall(r"^# ", text, flags=re.MULTILINE)) == 1
    sections = _sections(text)
    assert {"Metadata", "Key moments", "Capture gaps", "Transcript"} <= set(sections)
    assert "- Access: private" in sections["Metadata"]
    assert "No transcript exists" in sections["Transcript"]  # the sample has no speech
    assert sections["Capture gaps"].count("\n- ") >= 1

    block = re.search(r"```json\n(.*?)\n```", sections["Key moments"], re.DOTALL).group(1)
    moments = json.loads(block)
    assert moments and moments == sorted(moments, key=lambda m: m["t_ms"])
    for moment in moments:
        assert moment["frame_url"].startswith("./frames/") and "?" not in moment["frame_url"]
        assert (bundle / moment["frame_url"]).is_file()
        assert "x" not in moment and "source" not in moment  # never invented

    assert (bundle / "recording.md").read_bytes() == out.arec_path.read_bytes()
    manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
    for name, digest in manifest["files"].items():
        assert hashlib.sha256((bundle / name).read_bytes()).hexdigest() == digest
    assert [f["path"] for f in manifest["frames"]] == [m["frame_url"][2:] for m in moments]

    reread = read_arec(text)
    assert not reread.warnings and len(reread.key_moments) == len(moments)


def test_a_local_source_is_named_by_file_name_only(indexed: str, tmp_path: Path) -> None:
    text = export_arec(indexed, out_dir=tmp_path / "b").arec_path.read_text(encoding="utf-8")
    source_line = next(line for line in text.splitlines() if line.startswith("- Source:"))
    assert "\\" not in source_line and "/" not in source_line


def test_credential_query_parameters_leave_the_source_url() -> None:
    url = "https://cdn.example/v.mp4?X-Amz-Signature=abc&token=t&v=42&Expires=9"
    assert _public_source(url) == "https://cdn.example/v.mp4?v=42"
    assert _public_source("https://www.youtube.com/watch?v=abc&t=30") == \
        "https://www.youtube.com/watch?v=abc&t=30"


def test_exporting_an_unknown_video_fails_with_a_fix() -> None:
    with pytest.raises(WatchSkillError) as caught:
        export_arec("no-such-video")
    assert caught.value.code == "index.video_not_found" and caught.value.fix


# --- importing ----------------------------------------------------------------

def test_a_round_trip_keeps_frames_and_becomes_searchable(indexed: str, tmp_path: Path) -> None:
    from watch_skill.index import search_videos

    out = export_arec(indexed, out_dir=tmp_path / "bundle")
    imported = import_arec(out.bundle_dir)
    assert imported.video_id != indexed  # identity is the document's bytes
    assert imported.frames == out.key_moments
    assert imported.remote_frames_skipped == 0
    groups = search_videos("frame at")
    assert any(g["video"]["id"] == imported.video_id for g in groups)


def test_an_imported_fixture_answers_with_its_own_words(monkeypatch, tmp_path: Path) -> None:
    import httpx

    from watch_skill.index import search_videos

    def no_network(*args, **kwargs):
        raise AssertionError("import must not fetch anything")

    monkeypatch.setattr(httpx, "get", no_network)
    monkeypatch.setattr(httpx, "post", no_network)
    doc = tmp_path / "bug.arec"
    doc.write_text(_fixture("valid_minimal-hosted.arec"), encoding="utf-8")

    result = import_arec(doc)
    assert result.remote_frames_skipped == 1 and result.frames == 0
    hits = search_videos("Export CSV")
    texts = [h["text"] for g in hits for h in g["hits"]]
    assert any("[key moment] clicks Export CSV" in t for t in texts)
    assert any("Clicking Export CSV now." in t for t in texts)


def test_frames_outside_the_bundle_are_not_read(tmp_path: Path) -> None:
    from PIL import Image

    outside = tmp_path / "secret.jpg"
    Image.new("RGB", (8, 8)).save(outside)
    bundle = tmp_path / "bundle"
    (bundle / "frames").mkdir(parents=True)
    Image.new("RGB", (8, 8)).save(bundle / "frames" / "ok.jpg")
    moments = [
        {"t_ms": 1000, "caption": "inside", "frame_url": "./frames/ok.jpg"},
        {"t_ms": 2000, "caption": "escape", "frame_url": "../secret.jpg"},
        {"t_ms": 3000, "caption": "absolute", "frame_url": str(outside)},
    ]
    (bundle / "recording.arec").write_text(
        "<!-- arec\nspec_version: 1.4\nprofile: recording\n-->\n\n# Probe\n\n"
        "## Metadata\n- Access: private\n\n## Key moments\n```json\n"
        + json.dumps(moments) + "\n```\n\n## Capture gaps\n- none\n\n## Transcript\n[00:01] hi\n",
        encoding="utf-8",
    )
    assert import_arec(bundle).frames == 1


def test_editing_the_document_makes_the_import_stale(tmp_path: Path) -> None:
    from watch_skill.index.store import require_current

    doc = tmp_path / "notes.arec"
    doc.write_text(_fixture("valid_imported-context.arec"), encoding="utf-8")
    first = import_arec(doc)
    assert require_current(str(doc))["video_id"] == first.video_id

    doc.write_text(_fixture("valid_imported-context.arec") + "\n[00:05] added later\n",
                   encoding="utf-8")
    with pytest.raises(WatchSkillError) as caught:
        require_current(str(doc))
    assert caught.value.code.startswith("index.")


def test_a_missing_path_fails_with_a_fix(tmp_path: Path) -> None:
    with pytest.raises(AcquisitionError) as caught:
        import_arec(tmp_path / "nope.arec")
    assert caught.value.code == "acquire.arec_not_found" and caught.value.fix
    (tmp_path / "empty").mkdir()
    with pytest.raises(AcquisitionError):
        import_arec(tmp_path / "empty")


# --- surfaces -----------------------------------------------------------------

def test_every_surface_exports_and_imports(indexed: str, tmp_path: Path) -> None:
    pytest.importorskip("fastmcp")
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from fastmcp import Client
    from typer.testing import CliRunner

    from watch_skill.surfaces.api import create_app
    from watch_skill.surfaces.cli.main import app as cli
    from watch_skill.surfaces.mcp.server import mcp

    async def _call(tool: str, args: dict):
        async with Client(mcp) as client:
            return json.loads((await client.call_tool(tool, args)).content[0].text)

    via_mcp = asyncio.run(_call("export_arec", {"video": indexed, "out_dir": str(tmp_path / "m")}))
    client = TestClient(create_app())
    via_rest = client.post(f"/v1/videos/{indexed}/arec", json={"out_dir": str(tmp_path / "r")}).json()
    via_cli = json.loads(CliRunner().invoke(
        cli, ["export-arec", indexed, "--out", str(tmp_path / "c")]).stdout)
    texts = {Path(r["arec_path"]).read_text(encoding="utf-8")
             for r in (via_mcp, via_rest, via_cli)}
    assert len(texts) == 1

    doc = tmp_path / "fixture.arec"
    doc.write_text(_fixture("valid_imported-context.arec"), encoding="utf-8")
    ids = {
        asyncio.run(_call("import_arec", {"path": str(doc)}))["video_id"],
        client.post("/v1/arec/import", json={"path": str(doc)}).json()["video_id"],
        json.loads(CliRunner().invoke(cli, ["import-arec", str(doc)]).stdout)["video_id"],
    }
    assert len(ids) == 1

    missing = asyncio.run(_call("import_arec", {"path": str(tmp_path / "missing.arec")}))
    assert missing["error"] == "acquire.arec_not_found"
