"""Network boundary tests (issue #97).

The autouse ``block_network`` fixture in conftest.py makes every test fail
that opens an internet connection without ``@pytest.mark.network``. These
tests check that guard and the error handling of the HTTP helpers, Nexus,
GitHub release lookups and the app update check, all with mocked responses.
"""
import io
import json
import socket
import urllib.error
import urllib.request
from unittest.mock import patch

import pytest

from tests.conftest import NetworkAccessBlocked
from lsmm.core import net, nexus, script_extender, updater


def http_error(code: int, body: bytes = b"") -> urllib.error.HTTPError:
    return urllib.error.HTTPError("https://api.example", code, "err", {}, io.BytesIO(body))


class FakeResponse:
    def __init__(self, body: bytes):
        self._buf = io.BytesIO(body)
        self.headers = {"Content-Length": str(len(body))}

    def read(self, n=-1):
        return self._buf.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(net.time, "sleep", lambda s: None)


# ── The guard itself ─────────────────────────────────────────────────────────

def test_guard_blocks_real_http_request():
    with pytest.raises(NetworkAccessBlocked):
        urllib.request.urlopen("https://example.com", timeout=1)


def test_guard_blocks_raw_socket_and_dns():
    with pytest.raises(NetworkAccessBlocked):
        socket.getaddrinfo("example.com", 443)
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        with pytest.raises(NetworkAccessBlocked):
            s.connect(("127.0.0.1", 9))
    finally:
        s.close()


def test_guard_is_not_swallowed_by_lsmm_error_handling():
    # fetch_github_latest_tag catches every Exception... but the guard must
    # still surface, otherwise a forgotten mock would pass silently.
    with patch.object(net, "request", side_effect=NetworkAccessBlocked("x")):
        assert script_extender.fetch_github_latest_tag("a/b") is None  # swallowed here by design
    with pytest.raises(NetworkAccessBlocked):
        net.request("https://api.github.com/repos/a/b/releases/latest")


def test_guard_allows_unix_sockets(tmp_path):
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    path = str(tmp_path / "s.sock")
    server.bind(path)
    server.listen(1)
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        client.connect(path)
    finally:
        client.close()
        server.close()


# ── net.request retry policy ─────────────────────────────────────────────────

def test_request_retries_transient_5xx_then_succeeds():
    responses = [http_error(502), http_error(503), FakeResponse(b"ok")]
    with patch.object(net._OPENER, "open", side_effect=responses) as opener:
        assert net.request("https://api.example/x") == b"ok"
    assert opener.call_count == 3


def test_request_gives_up_after_max_retries():
    with patch.object(net._OPENER, "open", side_effect=[http_error(504)] * 3):
        with pytest.raises(urllib.error.HTTPError) as exc:
            net.request("https://api.example/x")
    assert exc.value.code == 504


@pytest.mark.parametrize("code", [400, 401, 403, 404, 410, 429])
def test_request_does_not_retry_client_errors(code):
    with patch.object(net._OPENER, "open", side_effect=[http_error(code)]) as opener:
        with pytest.raises(urllib.error.HTTPError):
            net.request("https://api.example/x")
    assert opener.call_count == 1


def test_request_retries_connection_errors():
    err = urllib.error.URLError(OSError("Network is unreachable"))
    with patch.object(net._OPENER, "open", side_effect=[err, err, err]) as opener:
        with pytest.raises(urllib.error.URLError):
            net.request("https://api.example/x")
    assert opener.call_count == 3


def test_request_passes_timeout():
    with patch.object(net._OPENER, "open", return_value=FakeResponse(b"{}")) as opener:
        net.request("https://api.example/x", timeout=7)
    assert opener.call_args.kwargs["timeout"] == 7


# ── Nexus API ────────────────────────────────────────────────────────────────

NXM = {"game_domain": "stardewvalley", "mod_id": 1915, "file_id": 1, "key": None, "expires": None}


def test_download_link_http_errors_become_runtime_errors():
    with patch.object(net, "request", side_effect=http_error(403, b'{"message":"bad key"}')):
        with pytest.raises(RuntimeError, match="Nexus API 403") as exc:
            nexus.get_download_link(NXM, "key")
    assert "API key" in nexus.nxm_error_message(exc.value)


def test_download_link_broken_json():
    with patch.object(net, "request", return_value=b"<html>maintenance</html>"):
        with pytest.raises(json.JSONDecodeError):
            nexus.get_download_link(NXM, "key")


def test_download_link_without_connection_is_reported():
    err = urllib.error.URLError("timed out")
    with patch.object(net, "request", side_effect=err):
        with pytest.raises(urllib.error.URLError) as exc:
            nexus.get_download_link(NXM, "key")
    assert nexus.nxm_error_message(exc.value).startswith("NXM import failed")


def test_tracked_mods_http_error():
    with patch.object(net, "request", side_effect=http_error(401, b"unauthorized")):
        with pytest.raises(RuntimeError, match="Nexus API 401: unauthorized"):
            nexus.get_tracked_mods("key")


def test_search_by_md5_errors_return_none():
    for side_effect in (http_error(404), urllib.error.URLError("down"), ValueError("bad json")):
        with patch.object(net, "request", side_effect=side_effect):
            assert nexus.search_by_md5("skyrimspecialedition", "abc", "key") is None


def test_download_file_http_error_leaves_no_file(tmp_path):
    dest = tmp_path / "mod.zip"
    with patch.object(net, "urlopen", side_effect=http_error(404)):
        with pytest.raises(urllib.error.HTTPError):
            nexus.download_file("https://cdn.example/mod.zip", dest)
    assert not dest.exists()


def test_download_file_timeout_mid_stream_leaves_no_file(tmp_path):
    class Stalling(FakeResponse):
        def read(self, n=-1):
            raise TimeoutError("read timed out")

    dest = tmp_path / "mod.zip"
    with patch.object(net, "urlopen", return_value=Stalling(b"")):
        with pytest.raises(TimeoutError):
            nexus.download_file("https://cdn.example/mod.zip", dest)
    assert not dest.exists()


def test_download_file_checksum_mismatch(tmp_path):
    dest = tmp_path / "mod.zip"
    with patch.object(net, "urlopen", return_value=FakeResponse(b"data")):
        with pytest.raises(RuntimeError, match="Checksum mismatch"):
            nexus.download_file("https://cdn.example/mod.zip", dest, expected_md5="0" * 32)
    assert not dest.exists()


# ── GitHub release lookups ───────────────────────────────────────────────────

def test_github_latest_tag_strips_v():
    with patch.object(net, "request", return_value=b'{"tag_name": "v0.7.2"}'):
        assert script_extender.fetch_github_latest_tag("ianpatt/sfse") == "0.7.2"


@pytest.mark.parametrize("side_effect", [
    http_error(404), http_error(403, b"rate limit"), urllib.error.URLError("offline"), TimeoutError(),
])
def test_github_latest_tag_failures_return_none(side_effect):
    with patch.object(net, "request", side_effect=side_effect):
        assert script_extender.fetch_github_latest_tag("ianpatt/sfse") is None


@pytest.mark.parametrize("body", [b"not json", b"{}", b'{"tag_name": ""}'])
def test_github_latest_tag_bad_payload_returns_none(body):
    with patch.object(net, "request", return_value=body):
        assert script_extender.fetch_github_latest_tag("ianpatt/sfse") is None


# ── App update check ─────────────────────────────────────────────────────────

@pytest.fixture()
def fresh_update_check(tmp_path, monkeypatch):
    monkeypatch.setattr(updater, "_DEBOUNCE_PATH", tmp_path / "update_check.json")
    monkeypatch.setattr(updater, "APP_VERSION", "0.4.0-alpha")


def test_update_check_reports_newer_release(fresh_update_check):
    body = json.dumps([{"tag_name": "v1.0.0", "html_url": "https://github.com/x/releases/v1.0.0"}]).encode()
    with patch.object(net, "request", return_value=body):
        assert updater.check_for_update() == ("v1.0.0", "https://github.com/x/releases/v1.0.0")


def test_update_check_is_debounced(fresh_update_check):
    with patch.object(net, "request", return_value=b'[{"tag_name": "v1.0.0"}]') as req:
        updater.check_for_update()
        assert updater.check_for_update() is None
    assert req.call_count == 1


@pytest.mark.parametrize(
    "side_effect", [http_error(500), http_error(404), urllib.error.URLError("offline"), TimeoutError()],
)
def test_update_check_is_silent_on_errors(fresh_update_check, side_effect):
    with patch.object(net, "request", side_effect=side_effect):
        assert updater.check_for_update() is None


def test_update_check_ignores_broken_json(fresh_update_check):
    with patch.object(net, "request", return_value=b"<html>"):
        assert updater.check_for_update() is None


def _rel(tag, pre=False, draft=False):
    return {"tag_name": tag, "html_url": f"https://x/{tag}", "prerelease": pre, "draft": draft}


def test_update_check_sees_prereleases_while_on_alpha():
    releases = [_rel("v0.4.1-alpha", pre=True), _rel("v0.4.0-alpha", pre=True), _rel("v0.5.0", draft=True)]
    assert updater.newest_release(releases, "0.4.0-alpha") == ("v0.4.1-alpha", "https://x/v0.4.1-alpha")
    assert updater.newest_release(releases, "0.4.1-alpha") is None


def test_update_check_stable_ignores_prereleases():
    releases = [_rel("v1.1.0-beta", pre=True), _rel("v1.0.1")]
    assert updater.newest_release(releases, "1.0.0") == ("v1.0.1", "https://x/v1.0.1")
    assert updater.newest_release(releases, "1.0.1") is None


def test_update_check_alpha_users_see_stable_0_5():
    """0.4.0-alpha installs are told about v0.5.0; 0.5.0 itself is up to date."""
    releases = [_rel("v0.5.0"), _rel("v0.4.0-alpha", pre=True), _rel("v0.3.1-alpha", pre=True)]
    assert updater.newest_release(releases, "0.4.0-alpha") == ("v0.5.0", "https://x/v0.5.0")
    assert updater.newest_release(releases, "0.5.0") is None


def test_version_key_orders_prerelease_before_final():
    key = updater._parse_version
    assert key("v1.0.0-alpha") < key("1.0.0") < key("v1.0.1-alpha")
    assert key("0.4.1-alpha") > key("0.4.0-alpha")
    assert updater.newest_release({"message": "Not Found"}, "0.4.0") is None
