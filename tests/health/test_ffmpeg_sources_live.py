"""The macOS ffmpeg host still answers the way the bootstrap expects.

The previous host removed its download API without notice, and the first
sign was a failed install on a Mac. This asks the real host for each
"latest" link and its checksum, without downloading a binary.
"""
from __future__ import annotations

import re

import pytest

from watch_skill.health import binaries

pytestmark = pytest.mark.network


@pytest.mark.parametrize("arch", ["arm64", "amd64"])
@pytest.mark.parametrize("tool", ["ffmpeg", "ffprobe"])
def test_each_macos_build_resolves_to_a_file_with_a_checksum(arch: str, tool: str) -> None:
    url = binaries._resolve_redirect(binaries.FFMPEG_MACOS_ZIP_URL.format(arch=arch, tool=tool))
    assert f"/macos/{arch}/" in url and url.endswith(f"/{tool}.zip"), url
    published = binaries._fetch_text(url + ".sha256").split()
    assert published and re.fullmatch(r"[0-9a-f]{64}", published[0]), published
