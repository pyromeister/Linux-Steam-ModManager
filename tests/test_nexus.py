import json
import urllib.error
from unittest.mock import patch

import pytest

from lsmm.core import nexus
from lsmm.core.nexus import (
    parse_nxm,
    get_download_link,
    get_mod_files,
    get_mod_files_data,
    check_update,
    fetch_collection,
    md5_file,
)


class TestParseNxm:
    def test_full_url_parses_all_fields(self):
        url = "nxm://skyrimspecialedition/mods/12345/files/67890?key=ABC&expires=9999999999&user_id=42"
        result = parse_nxm(url)
        assert result is not None
        assert result["game_domain"] == "skyrimspecialedition"
        assert result["mod_id"] == 12345
        assert result["file_id"] == 67890
        assert result["key"] == "ABC"
        assert result["expires"] == "9999999999"
        assert result["user_id"] == "42"

    def test_mod_id_and_file_id_are_ints(self):
        url = "nxm://starfield/mods/999/files/111?key=K&expires=1"
        result = parse_nxm(url)
        assert isinstance(result["mod_id"], int)
        assert isinstance(result["file_id"], int)

    def test_url_without_query_params_returns_none_values(self):
        url = "nxm://skyrimspecialedition/mods/12345/files/67890"
        result = parse_nxm(url)
        assert result is not None
        assert result["key"] is None
        assert result["expires"] is None
        assert result["user_id"] is None

    def test_non_nxm_scheme_returns_none(self):
        assert parse_nxm("https://www.nexusmods.com/skyrimspecialedition/mods/12345") is None

    def test_empty_string_returns_none(self):
        assert parse_nxm("") is None

    def test_random_string_returns_none(self):
        assert parse_nxm("not-a-url") is None

    def test_bare_nxm_scheme_returns_none(self):
        assert parse_nxm("nxm://") is None

    def test_case_insensitive_scheme(self):
        url = "NXM://skyrimspecialedition/mods/1/files/1"
        assert parse_nxm(url) is not None

    def test_various_game_domains(self):
        for domain in ("fallout4", "starfield", "oblivion"):
            result = parse_nxm(f"nxm://{domain}/mods/1/files/1")
            assert result["game_domain"] == domain


class TestMd5File:
    def test_md5_of_known_content(self, tmp_path):
        import hashlib
        p = tmp_path / "test.bin"
        p.write_bytes(b"hello")
        expected = hashlib.md5(b"hello").hexdigest()
        assert md5_file(p) == expected

    def test_md5_empty_file(self, tmp_path):
        import hashlib
        p = tmp_path / "empty.bin"
        p.write_bytes(b"")
        assert md5_file(p) == hashlib.md5(b"").hexdigest()


class TestApiHeaders:
    def test_headers_contain_apikey(self):
        headers = nexus._api_headers("mykey123")
        assert headers["apikey"] == "mykey123"

    def test_headers_contain_user_agent(self):
        headers = nexus._api_headers("k")
        assert "User-Agent" in headers

    def test_headers_contain_app_name(self):
        headers = nexus._api_headers("k")
        assert "Application-Name" in headers


class TestGetDownloadLink:
    def test_returns_uri_from_response(self):
        nxm = {"game_domain": "skyrimspecialedition", "mod_id": 1, "file_id": 1,
               "key": "K", "expires": "9999999999", "user_id": None}
        with patch("lsmm.core.nexus.net.request") as mock_req:
            mock_req.return_value = json.dumps([{"URI": "https://cdn.example.com/file.zip"}])
            uri = get_download_link(nxm, "apikey")
        assert uri == "https://cdn.example.com/file.zip"

    def test_raises_on_http_error(self):
        nxm = {"game_domain": "skyrimspecialedition", "mod_id": 1, "file_id": 1,
               "key": None, "expires": None, "user_id": None}
        err = urllib.error.HTTPError(url="", code=403, msg="Forbidden", hdrs=None, fp=None)
        err.read = lambda: b"Forbidden"
        with patch("lsmm.core.nexus.net.request", side_effect=err):
            with pytest.raises(RuntimeError, match="403"):
                get_download_link(nxm, "badkey")

    def test_raises_on_empty_response(self):
        nxm = {"game_domain": "skyrimspecialedition", "mod_id": 1, "file_id": 1,
               "key": None, "expires": None, "user_id": None}
        with patch("lsmm.core.nexus.net.request") as mock_req:
            mock_req.return_value = json.dumps([])
            with pytest.raises(RuntimeError, match="empty"):
                get_download_link(nxm, "apikey")

    def test_includes_key_and_expires_in_url(self):
        nxm = {"game_domain": "skyrimspecialedition", "mod_id": 1, "file_id": 1,
               "key": "MYKEY", "expires": "9999999999", "user_id": None}
        with patch("lsmm.core.nexus.net.request") as mock_req:
            mock_req.return_value = json.dumps([{"URI": "https://cdn.example.com/f.zip"}])
            get_download_link(nxm, "apikey")
        call_url = mock_req.call_args[0][0]
        assert "key=MYKEY" in call_url
        assert "expires=9999999999" in call_url


class TestGetModFiles:
    def test_returns_file_list(self):
        fake_files = [{"file_id": 1, "name": "main.zip", "category_name": "MAIN",
                       "uploaded_timestamp": 1000}]
        with patch("lsmm.core.nexus.net.request") as mock_req:
            mock_req.return_value = json.dumps({"files": fake_files})
            files = get_mod_files("skyrimspecialedition", 1, "apikey")
        assert len(files) == 1
        assert files[0]["name"] == "main.zip"

    def test_raises_on_http_error(self):
        err = urllib.error.HTTPError(url="", code=404, msg="Not Found", hdrs=None, fp=None)
        err.read = lambda: b"Not Found"
        with patch("lsmm.core.nexus.net.request", side_effect=err):
            with pytest.raises(RuntimeError, match="404"):
                get_mod_files("skyrimspecialedition", 1, "apikey")

    def test_normalises_id_list_to_file_id(self):
        fake_files = [{"id": [42, 0], "name": "main.zip", "category_name": "MAIN",
                       "uploaded_timestamp": 1000}]
        with patch("lsmm.core.nexus.net.request") as mock_req:
            mock_req.return_value = json.dumps({"files": fake_files})
            files = get_mod_files("skyrimspecialedition", 1, "apikey")
        assert files[0]["file_id"] == 42


class TestCheckUpdate:
    def _file(self, file_id, ts, name="main.zip", category="MAIN", version=None):
        f = {"file_id": file_id, "name": name,
             "category_name": category, "uploaded_timestamp": ts}
        if version is not None:
            f["version"] = version
        return f

    def _check(self, files, current, file_updates=None, version=""):
        with patch("lsmm.core.nexus.get_mod_files_data") as mock_data:
            mock_data.return_value = {"files": files, "file_updates": file_updates or []}
            return check_update("skyrimspecialedition", 1, current_file_id=current,
                                api_key="k", current_version=version)

    def test_returns_newer_file_with_same_name(self):
        result = self._check([self._file(1, 1000), self._file(2, 2000)], current=1)
        assert result["file_id"] == 2

    def test_returns_none_when_already_newest(self):
        assert self._check([self._file(2, 2000)], current=2) is None

    def test_returns_none_when_no_main_files(self):
        files = [self._file(1, 9999, category="OPTIONAL")]
        assert self._check(files, current=1) is None

    def test_other_main_variant_is_not_an_update(self):
        # Issue #146: several MAIN files (variants); the newest upload is a
        # different variant, not an update of the installed one.
        files = [self._file(1, 1000, name="Textures 2K"),
                 self._file(2, 2000, name="Textures 4K"),
                 self._file(3, 3000, name="Textures 8K")]
        assert self._check(files, current=1) is None
        assert self._check(files, current=2) is None

    def test_variant_gets_its_own_update(self):
        files = [self._file(1, 1000, name="Textures 2K", category="OLD_VERSION"),
                 self._file(2, 2000, name="Textures 4K"),
                 self._file(3, 3000, name="Textures 2K")]
        assert self._check(files, current=1)["file_id"] == 3
        assert self._check(files, current=2) is None

    def test_follows_author_update_chain(self):
        files = [self._file(1, 1000, name="Main A", category="OLD_VERSION"),
                 self._file(2, 2000, name="Main B", category="OLD_VERSION"),
                 self._file(3, 3000, name="Main C"),
                 self._file(9, 9000, name="Other variant")]
        chain = [{"old_file_id": 1, "new_file_id": 2, "uploaded_timestamp": 2000},
                 {"old_file_id": 2, "new_file_id": 3, "uploaded_timestamp": 3000}]
        assert self._check(files, current=1, file_updates=chain)["file_id"] == 3
        assert self._check(files, current=3, file_updates=chain) is None

    def test_chain_ending_in_deleted_file_stops_at_last_existing(self):
        files = [self._file(1, 1000, category="OLD_VERSION"), self._file(2, 2000, name="B")]
        chain = [{"old_file_id": 1, "new_file_id": 2}, {"old_file_id": 2, "new_file_id": 7}]
        assert self._check(files, current=1, file_updates=chain)["file_id"] == 2

    def test_chain_loop_does_not_hang(self):
        files = [self._file(1, 1000, name="A"), self._file(2, 2000, name="B")]
        chain = [{"old_file_id": 1, "new_file_id": 2}, {"old_file_id": 2, "new_file_id": 1}]
        assert self._check(files, current=1, file_updates=chain)["file_id"] == 2

    def test_missing_installed_file_id_is_never_an_update(self):
        files = [self._file(2, 2000)]
        assert self._check(files, current=None) is None
        assert self._check(files, current="") is None

    def test_installed_file_gone_with_one_main_left(self):
        assert self._check([self._file(5, 5000)], current=1)["file_id"] == 5

    def test_installed_file_gone_with_several_mains_is_unclear(self):
        files = [self._file(5, 5000, name="A"), self._file(6, 6000, name="B")]
        assert self._check(files, current=1) is None

    def test_old_version_with_single_main_left(self):
        files = [self._file(1, 1000, name="Old name", category="OLD_VERSION"),
                 self._file(2, 2000, name="New name")]
        assert self._check(files, current=1)["file_id"] == 2

    def test_string_file_id_from_manifest(self):
        assert self._check([self._file(2, 2000)], current="2") is None

    def test_same_version_is_not_an_update(self):
        files = [self._file(1, 1000, version="1.2"), self._file(2, 2000, version="1.2")]
        assert self._check(files, current=1, version="1.2") is None

    def test_older_numeric_version_is_not_an_update(self):
        files = [self._file(1, 1000, version="2.0"), self._file(2, 2000, version="1.9")]
        assert self._check(files, current=1, version="2.0") is None

    def test_newer_version_is_an_update(self):
        files = [self._file(1, 1000, version="1.2"), self._file(2, 2000, version="1.10")]
        assert self._check(files, current=1, version="1.2")["file_id"] == 2

    def test_non_numeric_versions_do_not_block(self):
        files = [self._file(1, 1000, version="beta"), self._file(2, 2000, version="rc1")]
        assert self._check(files, current=1, version="beta")["file_id"] == 2


class TestGetModFilesData:
    def test_returns_files_and_updates(self):
        payload = {"files": [{"id": [3, 0], "name": "a"}],
                   "file_updates": [{"old_file_id": 1, "new_file_id": 3}]}
        with patch("lsmm.core.nexus.net.request") as mock_req:
            mock_req.return_value = json.dumps(payload)
            data = get_mod_files_data("skyrimspecialedition", 1, "apikey")
        assert data["files"][0]["file_id"] == 3
        assert data["file_updates"] == payload["file_updates"]

    def test_missing_keys_give_empty_lists(self):
        with patch("lsmm.core.nexus.net.request") as mock_req:
            mock_req.return_value = json.dumps({})
            data = get_mod_files_data("skyrimspecialedition", 1, "apikey")
        assert data == {"files": [], "file_updates": []}


class TestFetchCollection:
    def test_returns_parsed_json(self):
        with patch("lsmm.core.nexus.net.request") as mock_req:
            mock_req.return_value = json.dumps({"name": "Cool Collection"})
            result = fetch_collection("cool-collection", "apikey")
        assert result["name"] == "Cool Collection"

    def test_returns_none_on_exception(self):
        with patch("lsmm.core.nexus.net.request", side_effect=Exception("fail")):
            result = fetch_collection("cool-collection", "apikey")
        assert result is None


class TestFetchCollectionGraphql:
    _response = {
        "data": {
            "collection": {
                "name": "My Collection",
                "game": {"domainName": "skyrimspecialedition"},
                "latestPublishedRevision": {
                    "modFiles": [
                        {
                            "optional": False,
                            "fileId": 67890,
                            "file": {"modId": 12345, "mod": {"name": "Cool Mod"}},
                        }
                    ]
                },
            }
        }
    }

    def test_returns_collection_with_mods(self):
        with patch("lsmm.core.nexus.net.request") as mock_req:
            mock_req.return_value = json.dumps(self._response)
            result = nexus.fetch_collection_graphql("my-collection", "apikey")
        assert result is not None
        assert result["name"] == "My Collection"
        assert result["game_domain"] == "skyrimspecialedition"
        assert len(result["mods"]) == 1
        assert result["mods"][0]["mod_id"] == 12345
        assert result["mods"][0]["file_id"] == 67890

    def test_returns_none_on_network_error(self):
        with patch("lsmm.core.nexus.net.request", side_effect=Exception("fail")):
            result = nexus.fetch_collection_graphql("my-collection", "apikey")
        assert result is None

    def test_returns_none_on_missing_data_key(self):
        with patch("lsmm.core.nexus.net.request") as mock_req:
            mock_req.return_value = json.dumps({"error": "not found"})
            result = nexus.fetch_collection_graphql("my-collection", "apikey")
        assert result is None

    def test_handles_empty_mod_files(self):
        response = {
            "data": {
                "collection": {
                    "name": "Empty",
                    "game": {"domainName": "fallout4"},
                    "latestPublishedRevision": {"modFiles": []},
                }
            }
        }
        with patch("lsmm.core.nexus.net.request") as mock_req:
            mock_req.return_value = json.dumps(response)
            result = nexus.fetch_collection_graphql("empty-col", "apikey")
        assert result["mods"] == []


# ── check_nxm_expiry ──────────────────────────────────────────────────────────

def test_check_nxm_expiry_raises_for_past():
    nxm = {"expires": "1"}
    with pytest.raises(nexus.NxmExpiredError):
        nexus.check_nxm_expiry(nxm)


def test_check_nxm_expiry_ok_for_future():
    import time
    nxm = {"expires": str(int(time.time()) + 3600)}
    nexus.check_nxm_expiry(nxm)


def test_check_nxm_expiry_ok_when_no_expires():
    nexus.check_nxm_expiry({"expires": None})


# ── _nxm_error_message ────────────────────────────────────────────────────────

def test_nxm_error_message_403():
    from lsmm.core.nexus import nxm_error_message as _nxm_error_message
    msg = _nxm_error_message(RuntimeError("Nexus API 403: Forbidden"))
    assert "API key" in msg


def test_nxm_error_message_404():
    from lsmm.core.nexus import nxm_error_message as _nxm_error_message
    msg = _nxm_error_message(RuntimeError("Nexus API 404: Not Found"))
    assert "not found" in msg.lower()


def test_nxm_error_message_410():
    from lsmm.core.nexus import nxm_error_message as _nxm_error_message
    msg = _nxm_error_message(RuntimeError("Nexus API 410: Gone"))
    assert "removed" in msg


def test_nxm_error_message_unknown():
    from lsmm.core.nexus import nxm_error_message as _nxm_error_message
    msg = _nxm_error_message(RuntimeError("some random error"))
    assert "NXM import failed" in msg


class TestGetModChangelogs:
    def test_returns_version_dict(self):
        fake = {"1.0": "Initial release", "1.1": "Bug fixes"}
        with patch("lsmm.core.nexus.net.request") as mock_req:
            mock_req.return_value = json.dumps(fake)
            result = nexus.get_mod_changelogs("skyrimspecialedition", 1, "apikey")
        assert result == fake

    def test_returns_empty_on_network_error(self):
        with patch("lsmm.core.nexus.net.request", side_effect=Exception("fail")):
            result = nexus.get_mod_changelogs("skyrimspecialedition", 1, "apikey")
        assert result == {}

    def test_returns_empty_when_response_not_dict(self):
        with patch("lsmm.core.nexus.net.request") as mock_req:
            mock_req.return_value = json.dumps([])
            result = nexus.get_mod_changelogs("skyrimspecialedition", 1, "apikey")
        assert result == {}

    def test_hits_correct_endpoint(self):
        with patch("lsmm.core.nexus.net.request") as mock_req:
            mock_req.return_value = json.dumps({})
            nexus.get_mod_changelogs("fallout4", 42, "apikey")
        url = mock_req.call_args[0][0]
        assert "fallout4" in url
        assert "42" in url
        assert "changelogs.json" in url
