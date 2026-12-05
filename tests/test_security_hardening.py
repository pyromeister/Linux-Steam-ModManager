"""Security hardening tests for issue #84: safe XML parsing and HTTPS-only networking."""
import io
import urllib.request
from unittest.mock import patch

import pytest

from lsmm.core import fomod, net
from lsmm.engines import rimworld

BILLION_LAUGHS = b"""<?xml version="1.0"?>
<!DOCTYPE lolz [
  <!ENTITY lol "lol">
  <!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">
  <!ENTITY lol3 "&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;">
]>
<config><moduleName>&lol3;</moduleName></config>
"""

XXE = b"""<?xml version="1.0"?>
<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>
<ModMetaData><packageId>&xxe;</packageId><name>evil</name></ModMetaData>
"""


# ── XML ──────────────────────────────────────────────────────────────────────

def test_fomod_rejects_entity_expansion():
    assert fomod._parse_xml(BILLION_LAUGHS) is None


def test_fomod_rejects_external_entity():
    assert fomod._parse_xml(XXE) is None


def test_fomod_still_parses_plain_xml():
    xml = b"<config><moduleName>Plain Mod</moduleName></config>"
    assert fomod._parse_xml(xml) is not None


def test_rimworld_about_with_xxe_falls_back_to_folder_name(tmp_path):
    mod_dir = tmp_path / "EvilMod"
    (mod_dir / "About").mkdir(parents=True)
    (mod_dir / "About" / "About.xml").write_bytes(XXE)
    assert rimworld._read_about(mod_dir) == {"packageId": "evilmod", "name": "EvilMod"}


def test_rimworld_modsconfig_rejects_entities(tmp_path, monkeypatch):
    cfg = tmp_path / "ModsConfig.xml"
    cfg.write_bytes(BILLION_LAUGHS)
    monkeypatch.setattr(rimworld, "MODSCONFIG_PATH", cfg)
    with pytest.raises(Exception):
        rimworld._read_modsconfig()


# ── HTTPS only ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("url", [
    "http://example.com/file.zip",
    "ftp://example.com/file.zip",
    "file:///etc/passwd",
])
def test_require_https_rejects_other_schemes(url):
    with pytest.raises(net.InsecureURLError):
        net.require_https(url)


def test_require_https_accepts_https():
    url = "https://api.nexusmods.com/v1/users/validate.json"
    assert net.require_https(url) == url


def test_urlopen_rejects_http_before_any_connection():
    with patch.object(net._OPENER, "open") as opener:
        with pytest.raises(net.InsecureURLError):
            net.urlopen("http://example.com/")
        with pytest.raises(net.InsecureURLError):
            net.urlopen(urllib.request.Request("http://example.com/"))
    opener.assert_not_called()


def test_urlopen_uses_https_only_opener():
    with patch.object(net._OPENER, "open", return_value="resp") as opener:
        assert net.urlopen("https://example.com/", timeout=5) == "resp"
    opener.assert_called_once_with("https://example.com/", timeout=5)


def test_redirect_to_http_is_refused():
    handler = net._HTTPSOnlyRedirectHandler()
    req = urllib.request.Request("https://example.com/a", headers={"apikey": "secret"})
    with pytest.raises(net.InsecureURLError):
        handler.redirect_request(req, io.BytesIO(), 302, "Found", {}, "http://evil.example/b")


def test_redirect_to_https_is_followed():
    handler = net._HTTPSOnlyRedirectHandler()
    req = urllib.request.Request("https://example.com/a")
    new = handler.redirect_request(req, io.BytesIO(), 302, "Found", {}, "https://cdn.example/b")
    assert new.full_url == "https://cdn.example/b"


def test_request_does_not_retry_insecure_url():
    with patch.object(net._OPENER, "open") as opener, patch("time.sleep") as sleep:
        with pytest.raises(net.InsecureURLError):
            net.request("http://example.com/")
    opener.assert_not_called()
    sleep.assert_not_called()
