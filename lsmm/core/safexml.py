"""Safe XML parsing for files that come from mod archives (#84).

Uses defusedxml when it is installed (it is a declared dependency). When LSMM
runs straight from a source checkout without ``pip install``, defusedxml may be
missing: then a small expat-based parser is used that refuses any DTD
(``<!DOCTYPE ...>``), which is what entity-expansion and external-entity
attacks need. FOMOD ModuleConfig.xml, RimWorld About.xml and ModsConfig.xml do
not use DTDs, so nothing legitimate is lost.
"""
from __future__ import annotations

import logging
import xml.etree.ElementTree as ET
from pyexpat import ExpatError, ParserCreate

logger = logging.getLogger(__name__)


class UnsafeXMLError(ValueError):
    """The document declares a DTD, which LSMM does not accept."""


try:
    import defusedxml.ElementTree as _defused
    from defusedxml import DefusedXmlException
    HAVE_DEFUSEDXML = True
except ModuleNotFoundError:  # running from a checkout without pip install
    _defused = None
    DefusedXmlException = UnsafeXMLError
    HAVE_DEFUSEDXML = False

#: Exceptions that mean "this XML could not be read safely".
XML_ERRORS = (ET.ParseError, DefusedXmlException, UnsafeXMLError)


def _refuse_dtd(*_args):
    raise UnsafeXMLError("XML documents with a DTD (<!DOCTYPE>) are not accepted")


def _fallback_fromstring(data: bytes | str) -> ET.Element:
    builder = ET.TreeBuilder()
    parser = ParserCreate(namespace_separator="}")
    parser.StartDoctypeDeclHandler = _refuse_dtd
    parser.EntityDeclHandler = _refuse_dtd
    parser.ExternalEntityRefHandler = _refuse_dtd

    def start(tag, attrs):
        builder.start(_qname(tag), {_qname(k): v for k, v in attrs.items()})

    parser.StartElementHandler = start
    parser.EndElementHandler = lambda tag: builder.end(_qname(tag))
    parser.CharacterDataHandler = builder.data
    try:
        parser.Parse(data, True)
    except ExpatError as e:
        err = ET.ParseError(str(e))
        err.code, err.position = e.code, (e.lineno, e.offset)
        raise err from None
    return builder.close()


def _qname(name: str) -> str:
    # expat gives "uri}local" for namespaced names; ElementTree uses "{uri}local"
    return "{" + name if "}" in name else name


def fromstring(data: bytes | str) -> ET.Element:
    if _defused is not None:
        return _defused.fromstring(data)
    return _fallback_fromstring(data)


def parse(path) -> ET.ElementTree:
    if _defused is not None:
        return _defused.parse(path)
    with open(path, "rb") as f:
        return ET.ElementTree(_fallback_fromstring(f.read()))


if not HAVE_DEFUSEDXML:
    logger.warning("defusedxml is not installed; using the built-in DTD-refusing XML parser. "
                   "Install LSMM with 'pip install .' to get all dependencies.")
