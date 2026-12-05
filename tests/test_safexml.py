"""Safe XML parsing, with and without defusedxml (#84, follow-up)."""
import xml.etree.ElementTree as ET

import pytest

from lsmm.core import safexml

FOMOD = b"""<?xml version="1.0" encoding="UTF-8"?>
<config xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
        xsi:noNamespaceSchemaLocation="http://qconsulting.ca/fo3/ModConfig5.0.xsd">
  <moduleName>Cool &amp; Mod</moduleName>
  <!-- comment -->
  <installSteps order="Explicit"><installStep name="Main"/></installSteps>
</config>"""

BOMB = b"""<?xml version="1.0"?>
<!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;&lol;&lol;">]>
<lolz>&lol2;</lolz>"""

XXE = b"""<?xml version="1.0"?>
<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>
<foo>&xxe;</foo>"""


@pytest.fixture(params=["defusedxml", "fallback"])
def parser(request, monkeypatch):
    if request.param == "fallback":
        monkeypatch.setattr(safexml, "_defused", None)
    elif safexml._defused is None:
        pytest.skip("defusedxml not installed")
    return safexml


def _dump(elem):
    return ET.tostring(elem)


def test_parses_like_elementtree(parser):
    assert _dump(parser.fromstring(FOMOD)) == _dump(ET.fromstring(FOMOD))


def test_utf16_with_bom(parser):
    data = FOMOD.replace(b"UTF-8", b"UTF-16").decode().encode("utf-16")
    assert parser.fromstring(data).find("moduleName").text == "Cool & Mod"


@pytest.mark.parametrize("doc", [BOMB, XXE], ids=["billion-laughs", "xxe"])
def test_rejects_entity_attacks(parser, doc):
    with pytest.raises(safexml.XML_ERRORS):
        parser.fromstring(doc)


def test_malformed_raises_parse_error(parser):
    with pytest.raises(ET.ParseError):
        parser.fromstring(b"<a><b></a>")


def test_parse_file(parser, tmp_path):
    path = tmp_path / "About.xml"
    path.write_bytes(b"<ModMetaData><packageId>a.b</packageId></ModMetaData>")
    assert parser.parse(path).getroot().findtext("packageId") == "a.b"
