"""Larian .pak and modsettings.lsx handling (#38)."""
import struct
import xml.etree.ElementTree as ET
import zlib

import pytest

from lsmm.core import larian
from lsmm.core.larian import ModSettings, Module, PakError

GUSTAVX = "cb555efe-2d9e-131f-8195-a89329d218ea"
MODSETTINGS = f'''<?xml version="1.0" encoding="UTF-8"?>
<save>
    <version major="4" minor="8" revision="0" build="10"/>
    <region id="ModuleSettings">
        <node id="root">
            <children>
                <node id="Mods">
                    <children>
                        <node id="ModuleShortDesc">
                            <attribute id="Folder" type="LSString" value="GustavX"/>
                            <attribute id="MD5" type="LSString" value=""/>
                            <attribute id="Name" type="LSString" value="GustavX"/>
                            <attribute id="PublishHandle" type="uint64" value="0"/>
                            <attribute id="UUID" type="guid" value="{GUSTAVX}"/>
                            <attribute id="Version64" type="int64" value="36028797018963968"/>
                        </node>
                    </children>
                </node>
            </children>
        </node>
    </region>
</save>
'''


def uuid(n):
    return f"00000000-0000-0000-0000-{n:012d}"


def meta(n, name, deps=(), folder=None):
    needed = "".join(
        f'<node id="ModuleShortDesc"><attribute id="Folder" type="LSString" value="{f}"/>'
        f'<attribute id="UUID" type="FixedString" value="{u}"/></node>' for f, u in deps)
    return f'''<?xml version="1.0" encoding="UTF-8"?><save><region id="Config"><node id="root"><children>
<node id="Dependencies"><children>{needed}</children></node>
<node id="ModuleInfo"><attribute id="Folder" type="LSString" value="{folder or name}"/>
<attribute id="Name" type="FixedString" value="{name}"/><attribute id="UUID" type="FixedString" value="{uuid(n)}"/>
<attribute id="Version64" type="int64" value="42"/></node></children></node></region></save>'''.encode()


def lz4_literals(data):
    """A valid LZ4 block that stores ``data`` without compressing it."""
    n = len(data)
    if n < 15:
        return bytes([n << 4]) + data
    rest = n - 15
    return b"\xf0" + b"\xff" * (rest // 255) + bytes([rest % 255]) + data


def make_pak(files, version=18, method=2):
    """Bytes of a pak holding ``files`` ({name: data})."""
    body, table = b"", b""
    for name, data in files.items():
        packed = {0: lambda d: d, 1: zlib.compress, 2: lz4_literals}[method](data)
        offset = 40 + len(body)
        size = len(data) if method else 0
        head = name.encode().ljust(256, b"\0")
        if version == 18:
            table += head + struct.pack("<IHBBII", offset, 0, 0, method, len(packed), size)
        else:
            table += head + struct.pack("<QQQIIII", offset, len(packed), size, 0, method, 0, 0)
        body += packed
    packed_table = lz4_literals(table)
    listing = struct.pack("<II", len(files), len(packed_table)) + packed_table
    header = b"LSPK" + struct.pack("<IQIBB16sH", version, 40 + len(body), len(listing), 0, 0, b"", 1)
    return header + body + listing


def mod_pak(n, name, deps=()):
    return make_pak({"Public/x.lsf": b"x" * 300, f"Mods/{name}/meta.lsx": meta(n, name, deps)})


def test_lz4_matches_and_overlaps():
    # 'abcd', then copy 4 bytes from 4 back; then 'x' and a run of it
    block = b"\x40abcd\x04\x00" + b"\x15x\x01\x00" + b"\x10z"
    assert larian.lz4_block_decompress(block, 19) == b"abcdabcd" + b"x" * 10 + b"z"
    for damaged in (b"\x40ab", b"\x14a\x09\x00", b"\xf0\xff"):
        with pytest.raises(PakError):
            larian.lz4_block_decompress(damaged, 100)


@pytest.mark.parametrize("version", [15, 16, 18])
@pytest.mark.parametrize("method", [0, 1, 2])
def test_read_module(tmp_path, version, method):
    pak = tmp_path / "a.pak"
    pak.write_bytes(make_pak({
        "Public/other.lsf": b"x", "Mods/Cool/meta.lsx": meta(
            1, "Cool", [("Lib", uuid(2)), ("GustavDev", uuid(3))])}, version, method))
    module = larian.read_module(pak)
    assert (module.uuid, module.name, module.version64) == (uuid(1), "Cool", "42")
    assert module.dependencies == [uuid(2)]  # the game itself is no dependency


def test_pak_without_meta_and_damaged_paks(tmp_path):
    pak = tmp_path / "a.pak"
    pak.write_bytes(make_pak({"Public/x": b"x"}))
    assert larian.read_module(pak) is None
    whole = mod_pak(1, "A")
    for data in (b"PK\x03\x04", b"LSPK", whole[:-40], whole[:4] + b"\x63" + whole[5:]):
        pak.write_bytes(data)
        with pytest.raises(PakError):
            larian.read_module(pak)


def module(n, **kw):
    return Module(uuid=uuid(n), name=f"M{n}", folder=f"M{n}", **kw)


@pytest.fixture()
def path(tmp_path):
    result = tmp_path / "modsettings.lsx"
    result.write_text(MODSETTINGS)
    return result


def names(path):
    return [m.name for m in ModSettings(path).modules()]


def test_modsettings_round_trip(path):
    settings = ModSettings(path)
    assert settings.save() is False and not path.with_name("modsettings.lsx.lsmm-bak").exists()
    settings.add(module(1))
    settings.add(module(2))
    settings.add(module(3), before={uuid(2)})
    assert settings.save() is True
    assert names(path) == ["GustavX", "M1", "M3", "M2"]
    assert path.with_name("modsettings.lsx.lsmm-bak").read_text() == MODSETTINGS
    root = ET.parse(path).getroot()
    assert root.find("version").get("minor") == "8"  # untouched
    settings.reorder([uuid(2), uuid(1)])
    settings.remove({uuid(3), GUSTAVX})
    settings.save()
    assert names(path) == ["GustavX", "M2", "M1"]


def test_old_format_keeps_mod_order_in_step(path):
    path.write_text(MODSETTINGS.replace(
        '<node id="Mods">', '<node id="ModOrder"/><node id="Mods">'))
    settings = ModSettings(path)
    settings.add(module(1))
    settings.add(module(2))
    settings.reorder([uuid(2), uuid(1)])
    settings.save()
    order = ET.parse(path).getroot().find(".//node[@id='ModOrder']")
    assert [a.get("value") for a in order.iter("attribute")] == [uuid(2), uuid(1)]


def test_missing_or_damaged_modsettings(tmp_path):
    with pytest.raises(RuntimeError, match="start Baldur's Gate 3 once"):
        ModSettings(tmp_path / "none.lsx")
    (tmp_path / "bad.lsx").write_text("<save>")
    with pytest.raises(RuntimeError, match="damaged"):
        ModSettings(tmp_path / "bad.lsx")
