"""NXM downloads: local file name and archive format detection.

Nexus CDN URLs do not always end in the archive's real name, so a file saved
under the URL's last path segment could have no extension and extract() then
failed with "Unsupported archive format".
"""
import io
import zipfile

import py7zr
import pytest

from lsmm.core.installer import (
    detect_archive_format,
    ensure_archive_suffix,
    extract,
)
from lsmm.core.nexus import nxm_archive_filename

NXM = {"game_domain": "cyberpunk2077", "mod_id": 3518, "file_id": 167644}


def _zip_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("archive/pc/mod/example.archive", b"data")
    return buf.getvalue()


class TestNxmArchiveFilename:
    def test_prefers_nexus_file_name(self):
        url = "https://cf-files.nexusmods.com/cdn/3333/3518/download?md5=x&expires=1"
        entry = {"file_id": 167644, "file_name": "Some Mod-3518-1-2-1700000000.zip"}
        assert nxm_archive_filename(url, NXM, entry) == "Some Mod-3518-1-2-1700000000.zip"

    def test_decodes_percent_encoded_url_name(self):
        url = "https://cf-files.nexusmods.com/cdn/3333/3518/Some%20Mod-3518-1-2.7z?md5=x"
        assert nxm_archive_filename(url, NXM) == "Some Mod-3518-1-2.7z"

    def test_url_without_extension_keeps_segment(self):
        url = "https://cdn.example.com/files/abc123?expires=1"
        assert nxm_archive_filename(url, NXM) == "abc123"

    def test_falls_back_to_ids(self):
        assert nxm_archive_filename("https://cdn.example.com/", NXM) == "mod_3518_167644"

    @pytest.mark.parametrize("bad", ["../../evil.zip", "a/b.zip", "..", "x\x00y.zip"])
    def test_file_name_is_single_safe_component(self, bad):
        name = nxm_archive_filename("https://cdn.example.com/", NXM, {"file_name": bad})
        assert "/" not in name and "\x00" not in name
        assert name not in ("", ".", "..")

    def test_ignores_non_string_file_name(self):
        url = "https://cdn.example.com/files/Mod.zip"
        assert nxm_archive_filename(url, NXM, {"file_name": None}) == "Mod.zip"


class TestDetectArchiveFormat:
    def test_zip(self, tmp_path):
        p = tmp_path / "noext"
        p.write_bytes(_zip_bytes())
        assert detect_archive_format(p) == ".zip"

    def test_7z(self, tmp_path):
        p = tmp_path / "noext"
        with py7zr.SevenZipFile(p, mode="w") as z:
            z.writestr(b"x", "a.txt")
        assert detect_archive_format(p) == ".7z"

    @pytest.mark.parametrize("magic", [b"Rar!\x1a\x07\x00", b"Rar!\x1a\x07\x01\x00"])
    def test_rar4_and_rar5(self, tmp_path, magic):
        p = tmp_path / "noext"
        p.write_bytes(magic + b"rest")
        assert detect_archive_format(p) == ".rar"

    def test_unknown_and_missing(self, tmp_path):
        p = tmp_path / "x.zip"
        p.write_bytes(b"<html>nope</html>")
        assert detect_archive_format(p) is None
        assert detect_archive_format(tmp_path / "missing") is None


class TestEnsureArchiveSuffix:
    def test_adds_missing_extension_then_extracts(self, tmp_path):
        p = tmp_path / "Some Mod-3518-1-2"
        p.write_bytes(_zip_bytes())
        fixed = ensure_archive_suffix(p)
        assert fixed.name == "Some Mod-3518-1-2.zip"
        assert fixed.exists() and not p.exists()
        extract(fixed, tmp_path / "out")
        assert (tmp_path / "out" / "archive/pc/mod/example.archive").exists()

    def test_dotted_name_without_real_extension(self, tmp_path):
        p = tmp_path / "Mod v1.2"
        p.write_bytes(_zip_bytes())
        assert ensure_archive_suffix(p).name == "Mod v1.2.zip"

    def test_keeps_matching_extension(self, tmp_path):
        p = tmp_path / "mod.ZIP"
        p.write_bytes(_zip_bytes())
        assert ensure_archive_suffix(p) == p

    def test_wrong_extension_is_corrected(self, tmp_path):
        p = tmp_path / "mod.rar"
        p.write_bytes(_zip_bytes())
        assert ensure_archive_suffix(p).name == "mod.rar.zip"

    def test_html_error_page_gets_clear_message(self, tmp_path):
        p = tmp_path / "download"
        p.write_bytes(b"<!DOCTYPE html><html>Access denied</html>")
        with pytest.raises(ValueError, match="Unsupported archive format.*web page"):
            ensure_archive_suffix(p)

    def test_empty_file_message(self, tmp_path):
        p = tmp_path / "download"
        p.write_bytes(b"")
        with pytest.raises(ValueError, match="empty"):
            ensure_archive_suffix(p)
