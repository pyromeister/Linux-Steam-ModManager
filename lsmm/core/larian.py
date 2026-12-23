"""Larian file formats: ``.pak`` module info and ``modsettings.lsx`` (#38).

Only what a mod manager needs: reading ``meta.lsx`` out of a pak and changing
the list of active modules in ``modsettings.lsx``, without external tools.
"""
from __future__ import annotations

import copy
import json
import logging
import os
import re
import shutil
import struct
import tempfile
import xml.etree.ElementTree as ET
import zlib
from dataclasses import asdict, dataclass, field
from pathlib import Path

from lsmm.core import safexml

logger = logging.getLogger(__name__)

SIGNATURE = b"LSPK"
DEFAULT_VERSION64 = "36028797018963968"  # 1.0.0.0
BACKUP_SUFFIX = ".lsmm-bak"
MAX_FILE_LIST = 64 * 1024 * 1024
MAX_META = 4 * 1024 * 1024
_META_RE = re.compile(r"^Mods/[^/]+/meta\.lsx$", re.IGNORECASE)
_UUID_RE = re.compile(r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$", re.IGNORECASE)

# The game itself. Its entry must stay first and is never LSMM's to change.
BASE_UUIDS = frozenset({
    "28ac9ce2-2aba-8cda-b3b5-6e922f71b6b8",  # GustavDev, up to patch 7
    "cb555efe-2d9e-131f-8195-a89329d218ea",  # GustavX, since patch 8
})
BASE_NAMES = frozenset({
    "gustav", "gustavdev", "gustavx", "shared", "shareddev", "engine", "game",
    "honour", "honourx", "mainui", "modbrowser", "crossplayui", "photomode",
    "dicesset_01", "dicesset_02", "dicesset_03", "dicesset_04", "dicesset_05",
    "dicesset_06", "dicesset_07", "fw3",
})


class PakError(ValueError):
    """The file is not a pak LSMM can read."""


@dataclass
class Module:
    uuid: str
    name: str
    folder: str
    version64: str = DEFAULT_VERSION64
    md5: str = ""
    publish_handle: str = "0"
    dependencies: list[str] = field(default_factory=list)

    def __post_init__(self):
        self.uuid = self.uuid.strip().lower()

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def is_base(self) -> bool:
        return self.uuid in BASE_UUIDS or self.folder.casefold() in BASE_NAMES


# ── LZ4 ──────────────────────────────────────────────────────────────────────

def lz4_block_decompress(data: bytes, size: int) -> bytes:
    """Decode one raw LZ4 block into exactly ``size`` bytes."""
    out = bytearray()
    pos, end = 0, len(data)

    def length(value: int, pos: int) -> tuple[int, int]:
        if value == 15:
            while True:
                extra = data[pos]
                pos += 1
                value += extra
                if extra != 255:
                    break
        return value, pos

    try:
        while pos < end:
            token = data[pos]
            literals, pos = length(token >> 4, pos + 1)
            if pos + literals > end:
                raise PakError("Damaged LZ4 data")
            out += data[pos:pos + literals]
            pos += literals
            if pos >= end:
                break
            offset = data[pos] | data[pos + 1] << 8
            match, pos = length(token & 15, pos + 2)
            match += 4
            if not 0 < offset <= len(out) or len(out) + match > size:
                raise PakError("Damaged LZ4 data")
            start = len(out) - offset
            if offset >= match:
                out += out[start:start + match]
            else:
                chunk = bytes(out[start:])
                out += (chunk * (match // offset + 1))[:match]
    except IndexError:
        raise PakError("Damaged LZ4 data") from None
    if len(out) != size:
        raise PakError("Damaged LZ4 data")
    return bytes(out)


def _decompress(data: bytes, method: int, size: int) -> bytes:
    if method == 0:
        return data
    if method == 1:
        return zlib.decompressobj().decompress(data, size)
    if method == 2:
        return lz4_block_decompress(data, size)
    if method == 3:
        try:
            from compression import zstd  # Python 3.14+
        except ImportError:
            raise PakError("The pak uses zstd compression, which needs Python 3.14") from None
        return zstd.ZstdDecompressor().decompress(data, size)
    raise PakError(f"Unknown compression method {method}")


# ── Paks ─────────────────────────────────────────────────────────────────────

def is_pak(path: Path) -> bool:
    with path.open("rb") as f:
        return f.read(4) == SIGNATURE


def _entries(f, total: int):
    """Yield ``(name, offset, size on disk, uncompressed size, part, method)``."""
    header = f.read(16)
    if len(header) < 16 or header[:4] != SIGNATURE:
        raise PakError("Not a Larian .pak file")
    version, offset = struct.unpack_from("<IQ", header, 4)
    if version not in (15, 16, 18):
        raise PakError(f"Unsupported .pak version {version}")
    f.seek(offset)
    head = f.read(8)
    if len(head) < 8:
        raise PakError("Damaged .pak: no file list")
    count, packed = struct.unpack("<II", head)
    entry_size = 272 if version == 18 else 296
    if count * entry_size > MAX_FILE_LIST or packed > total:
        raise PakError("Damaged .pak: implausible file list")
    table = lz4_block_decompress(f.read(packed), count * entry_size)
    for start in range(0, len(table), entry_size):
        name = table[start:start + 256].split(b"\0", 1)[0].decode("utf-8", "replace")
        if version == 18:
            low, high, part, flags, disk, size = struct.unpack_from("<IHBBII", table, start + 256)
            yield name, low | high << 32, disk, size, part, flags & 0x0F
        else:
            where, disk, size, part, flags = struct.unpack_from("<QQQII", table, start + 256)
            yield name, where, disk, size, part, flags & 0x0F


def read_module(pak: Path) -> Module | None:
    """The module a pak declares, or None for a pak without ``meta.lsx``.

    Paks without it only replace game files; the game loads them without an
    entry in modsettings.lsx. Raises PakError when the pak cannot be read.
    """
    total = pak.stat().st_size
    with pak.open("rb") as f:
        for name, offset, disk, size, part, method in _entries(f, total):
            if not _META_RE.match(name.replace("\\", "/")):
                continue
            if part or max(disk, size) > MAX_META or offset + disk > total:
                raise PakError("Damaged .pak: cannot read meta.lsx")
            f.seek(offset)
            try:
                data = _decompress(f.read(disk), method, size)
            except zlib.error as error:
                raise PakError(f"Damaged .pak: {error}") from error
            return parse_meta(data)
    return None


def _attributes(node: ET.Element) -> dict[str, str]:
    return {a.get("id", ""): a.get("value", "") for a in node.findall("attribute")}


def parse_meta(data: bytes) -> Module:
    try:
        root = safexml.fromstring(data.rstrip(b"\0"))
    except safexml.XML_ERRORS as error:
        raise PakError(f"meta.lsx is not valid XML: {error}") from error
    info = root.find(".//node[@id='ModuleInfo']")
    values = _attributes(info) if info is not None else {}
    if not _UUID_RE.match(values.get("UUID", "").strip()):
        raise PakError("meta.lsx has no module UUID")
    dependencies = [
        needed.get("UUID", "").strip().lower()
        for needed in map(_attributes, root.findall(
            ".//node[@id='Dependencies']//node[@id='ModuleShortDesc']"))
        if needed.get("Folder", "").casefold() not in BASE_NAMES
    ]
    name = values.get("Name") or values.get("Folder") or values["UUID"]
    return Module(
        uuid=values["UUID"], name=name, folder=values.get("Folder") or name,
        version64=values.get("Version64") or DEFAULT_VERSION64, md5=values.get("MD5", ""),
        publish_handle=values.get("PublishHandle") or "0",
        dependencies=[uuid for uuid in dependencies if uuid],
    )


def module_from_info_json(path: Path) -> Module | None:
    """The only module an ``info.json`` next to the pak names, else None."""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig", errors="replace"))
        mods = next((v for k, v in data.items() if k.casefold() == "mods"), [])
        if len(mods) != 1:
            return None
        values = {k.casefold(): str(v) for k, v in mods[0].items() if v is not None}
    except (OSError, ValueError, AttributeError, TypeError):
        return None
    name = values.get("name") or values.get("modname")
    folder = values.get("folder") or values.get("foldername") or name
    if not name or not _UUID_RE.match(values.get("uuid", "").strip()):
        return None
    return Module(uuid=values["uuid"], name=name, folder=folder)


# ── modsettings.lsx ──────────────────────────────────────────────────────────

class ModSettings:
    """The list of active modules. Unknown entries and nodes stay as they are."""

    def __init__(self, path: Path):
        self.path = path
        try:
            self.root = safexml.fromstring(path.read_bytes())
        except FileNotFoundError:
            raise RuntimeError(
                "modsettings.lsx not found: start Baldur's Gate 3 once up to the main menu, "
                "then try again"
            ) from None
        except safexml.XML_ERRORS as error:
            raise RuntimeError(f"{path.name} is damaged: {error}") from error
        self._mods = self._list("Mods")
        if self._mods is None:
            raise RuntimeError(f"{path.name} has no list of mods; start the game once to repair it")
        self._order = self._list("ModOrder")  # only before patch 7
        self._before = ET.tostring(self.root)

    def _list(self, node_id: str) -> ET.Element | None:
        node = self.root.find(f".//node[@id='{node_id}']")
        if node is None:
            return None
        children = node.find("children")
        return children if children is not None else ET.SubElement(node, "children")

    @staticmethod
    def _uuid(node: ET.Element) -> str:
        return _attributes(node).get("UUID", "").strip().lower()

    def modules(self) -> list[Module]:
        """Active modules in load order, the game's own ones included."""
        result = []
        for node in self._mods.findall("node"):
            values = _attributes(node)
            name = values.get("Name") or values.get("Folder") or values.get("UUID", "")
            result.append(Module(
                uuid=values.get("UUID", ""), name=name, folder=values.get("Folder", ""),
                version64=values.get("Version64", ""), md5=values.get("MD5", ""),
            ))
        return result

    def active_uuids(self) -> set[str]:
        return {module.uuid for module in self.modules()}

    def add(self, module: Module, before: set[str] = frozenset()) -> None:
        """Activate ``module``, in front of the first module listed in ``before``.

        An existing entry keeps its place and gets the new version.
        """
        node = ET.Element("node", id="ModuleShortDesc")
        for key, kind, value in (
            ("Folder", "LSString", module.folder), ("MD5", "LSString", module.md5),
            ("Name", "LSString", module.name), ("PublishHandle", "uint64", module.publish_handle),
            ("UUID", "guid", module.uuid), ("Version64", "int64", module.version64),
        ):
            ET.SubElement(node, "attribute", id=key, type=kind, value=value)
        order = ET.Element("node", id="Module")
        ET.SubElement(order, "attribute", id="UUID", type="FixedString", value=module.uuid)
        for target, new in ((self._mods, node), (self._order, order)):
            if target is None:
                continue
            uuids = [self._uuid(child) for child in target]
            if module.uuid in uuids:
                index = uuids.index(module.uuid)
                target.remove(target[index])
            else:
                index = next((i for i, u in enumerate(uuids) if u in before), len(uuids))
            target.insert(index, new)

    def remove(self, uuids: set[str]) -> None:
        for target in (self._mods, self._order):
            for child in list(target if target is not None else ()):
                if self._uuid(child) in uuids - BASE_UUIDS:
                    target.remove(child)

    def reorder(self, uuids: list[str]) -> None:
        """Put the game first, then ``uuids`` in this order, then everything else."""
        rank = {uuid: index for index, uuid in enumerate(uuids)}
        base = {m.uuid for m in self.modules() if m.is_base}
        for target in (self._mods, self._order):
            if target is None:
                continue
            children = sorted(target, key=lambda c: (
                -1 if self._uuid(c) in base else rank.get(self._uuid(c), len(rank))))
            target[:] = children

    def save(self) -> bool:
        """Write the file if something changed; the old one stays as a backup."""
        if ET.tostring(self.root) == self._before:
            return False
        tree = ET.ElementTree(copy.deepcopy(self.root))
        ET.indent(tree, space="    ")
        shutil.copy2(self.path, self.path.with_name(self.path.name + BACKUP_SUFFIX))
        fd, name = tempfile.mkstemp(prefix=f".{self.path.name}.", dir=self.path.parent)
        try:
            with os.fdopen(fd, "wb") as f:
                tree.write(f, encoding="utf-8", xml_declaration=True)
            shutil.copymode(self.path, name)
            os.replace(name, self.path)
        except BaseException:
            Path(name).unlink(missing_ok=True)
            raise
        self._before = ET.tostring(self.root)
        return True
