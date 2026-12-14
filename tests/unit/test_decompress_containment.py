"""decompress must keep tar members inside the destination (CVE-2007-4559)."""

import io
import tarfile
import zipfile
from pathlib import Path

import pytest

from filesystem_mcp.tools.portmanteau_file import _decompress_archive


def _tar(path: Path, members: list[tuple[str, bytes]]) -> Path:
    with tarfile.open(path, "w:gz") as tf:
        for name, data in members:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    return path


@pytest.mark.asyncio
async def test_tar_traversal_member_is_refused(tmp_path):
    archive = _tar(tmp_path / "evil.tar.gz", [("good.txt", b"ok"), ("../../escaped.txt", b"pwned")])
    out = tmp_path / "a" / "out"
    result = await _decompress_archive(str(archive), str(out), overwrite=False)
    assert result["success"] is False
    assert not (tmp_path / "escaped.txt").exists()


@pytest.mark.asyncio
async def test_tar_normal_extracts(tmp_path):
    archive = _tar(tmp_path / "ok.tar.gz", [("a.txt", b"a")])
    out = tmp_path / "out"
    result = await _decompress_archive(str(archive), str(out), overwrite=False)
    assert result["success"] is True
    assert (out / "a.txt").read_bytes() == b"a"


@pytest.mark.asyncio
async def test_zip_still_extracts(tmp_path):
    archive = tmp_path / "ok.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("a.txt", "a")
    out = tmp_path / "out"
    result = await _decompress_archive(str(archive), str(out), overwrite=False)
    assert result["success"] is True
    assert (out / "a.txt").read_text() == "a"
