"""REFramework engine (#41): framework setup, routing, pak numbering, activation."""
import hashlib
import io
import json
import zipfile

import pytest

from lsmm.core import github_release, net
from lsmm.core.installer import ArchiveVariantsError, ConflictError, load_manifest
from lsmm.core.utils import load_engine
from lsmm.engines import reframework
from lsmm.engines.reframework import REFrameworkEngine

PATCH = "re_chunk_000.pak.sub_000.pak.patch_{:03d}.pak"


class FakeResponse:
    def __init__(self, body):
        self._buf = io.BytesIO(body)
        self.headers = {"Content-Length": str(len(body))}

    def read(self, n=-1):
        return self._buf.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def make_zip(path, files):
    with zipfile.ZipFile(path, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return path


@pytest.fixture()
def engine(tmp_path, monkeypatch, lsmm_data):
    monkeypatch.setattr(reframework, "find_library_for_app", lambda _: tmp_path / "steam")
    monkeypatch.setattr(REFrameworkEngine, "ensure_wine_dll_overrides", lambda self: None)
    monkeypatch.setattr(REFrameworkEngine, "remove_wine_dll_overrides", lambda self: False)
    result = REFrameworkEngine({
        "steam_app_id": "2246340", "install_subdir": "MonsterHunterWilds",
        "slug": "monster_hunter_wilds", "proton": True,
    })
    result.game_root.mkdir(parents=True)
    for number in (1, 2):
        (result.game_root / PATCH.format(number)).write_bytes(b"official %d" % number)
    return result


def patches(engine):
    return {p.name[-7:-4]: p.read_bytes() for p in engine.game_root.glob("*.patch_*.pak")}


def active(engine):
    return {m["name"]: m["active"] for m in engine.list_mods()}


def test_bundled_profile_loads():
    engine = load_engine("monster_hunter_wilds")
    assert isinstance(engine, REFrameworkEngine) and engine.needs_wine_dll_overrides()


def test_folder_name_comes_from_steam(tmp_path, monkeypatch):
    lib = tmp_path / "steam"
    (lib / "steamapps").mkdir(parents=True)
    (lib / "steamapps/appmanifest_2246340.acf").write_text('"AppState"\n{\n\t"installdir"\t\t"MH Wilds"\n}\n')
    monkeypatch.setattr(reframework, "find_library_for_app", lambda _: lib)
    engine = REFrameworkEngine({"steam_app_id": "2246340", "install_subdir": "Other", "slug": "x"})
    assert engine.game_root == lib / "steamapps/common/MH Wilds"


# ── Framework ────────────────────────────────────────────────────────────────

def serve(monkeypatch, body, digest):
    releases = [
        {"tag_name": "draft", "draft": True, "assets": [{"name": "MHWILDS.zip"}]},
        {"tag_name": "nightly-2", "prerelease": True, "assets": [
            {"name": "RE4.zip", "browser_download_url": "https://example.invalid/re4"},
            {"name": "MHWILDS.zip", "digest": digest,
             "browser_download_url": "https://example.invalid/mhwilds"}]},
    ]
    monkeypatch.setattr(net, "request", lambda *a, **k: json.dumps(releases).encode())
    monkeypatch.setattr(github_release.net, "urlopen", lambda *a, **k: FakeResponse(body))


def framework_zip(tmp_path):
    return make_zip(tmp_path / "fw.zip", {
        "dinput8.dll": b"MZ", "openvr_api.dll": b"vr", "reframework/x.txt": b""}).read_bytes()


def test_setup_installs_only_the_dll(engine, tmp_path, monkeypatch):
    body = framework_zip(tmp_path)
    serve(monkeypatch, body, "sha256:" + hashlib.sha256(body).hexdigest())
    assert engine.setup_framework() == "nightly-2"
    assert engine.is_framework_installed()
    assert not (engine.game_root / "openvr_api.dll").exists()
    assert load_manifest(engine.game_slug)["REFramework"]["nexus"]["version"] == "nightly-2"
    assert engine.list_mods()[0]["kind"] == "framework"
    engine.uninstall("REFramework")
    assert not engine.is_framework_installed() and engine.list_mods() == []


def test_setup_refuses_a_wrong_checksum(engine, tmp_path, monkeypatch):
    serve(monkeypatch, framework_zip(tmp_path), "sha256:" + "0" * 64)
    with pytest.raises(RuntimeError, match="SHA-256"):
        engine.setup_framework()
    assert not engine.is_framework_installed()


# ── Routing ──────────────────────────────────────────────────────────────────

def test_loose_files_scripts_and_wrapper_folder(engine, tmp_path):
    engine.install(make_zip(tmp_path / "Mod.zip", {
        "Mod/modinfo.ini": "name=Mod", "Mod/screen.png": "x",
        "Mod/natives/stm/a.tex": "a", "Mod/reframework/autorun/a.lua": "lua"}))
    root = engine.game_root
    assert (root / "natives/STM/a.tex").read_text() == "a"  # one spelling on Linux
    assert (root / "reframework/autorun/a.lua").exists()
    assert not (root / "modinfo.ini").exists() and not (root / "screen.png").exists()
    engine.uninstall("Mod")
    assert not (root / "natives").exists() and engine.list_mods() == []


def test_folder_spelling_follows_other_mods(engine, tmp_path):
    engine.install(make_zip(tmp_path / "A.zip", {"natives/STM/GameDesign/a": "a"}))
    engine.install(make_zip(tmp_path / "B.zip", {"natives/stm/gamedesign/b": "b"}))
    assert sorted(p.name for p in (engine.game_root / "natives/STM/GameDesign").iterdir()) == ["a", "b"]


def test_single_script_goes_to_autorun(engine, tmp_path):
    engine.install(make_zip(tmp_path / "S.zip", {"fast.lua": "x"}))
    assert (engine.game_root / "reframework/autorun/fast.lua").exists()


def test_option_folders_are_a_choice(engine, tmp_path):
    archive = make_zip(tmp_path / "V.zip", {
        "V/Red/modinfo.ini": "", "V/Red/natives/STM/c": "red",
        "V/Blue/modinfo.ini": "", "V/Blue/natives/STM/c": "blue"})
    with pytest.raises(ArchiveVariantsError) as error:
        engine.install(archive)
    assert error.value.variants == ["V/Blue", "V/Red"]
    engine.install(archive, variant="V/Red")
    assert (engine.game_root / "natives/STM/c").read_text() == "red"
    assert load_manifest(engine.game_slug)["V"]["variant"] == "V/Red"


def test_unknown_archives_are_refused(engine, tmp_path):
    with pytest.raises(ValueError, match="No mod files"):
        engine.install(make_zip(tmp_path / "x.zip", {"readme.txt": "x"}))
    with pytest.raises(ValueError, match="Engine tab"):
        engine.install(make_zip(tmp_path / "y.zip", {"dinput8.dll": "x"}))
    assert engine.list_mods() == []


# ── Paks ─────────────────────────────────────────────────────────────────────

def test_paks_follow_the_game_patches_without_gaps(engine, tmp_path):
    for name in ("A", "B", "C"):
        engine.install(make_zip(tmp_path / f"{name}.zip", {PATCH.format(77): name}))
    official = {"001": b"official 1", "002": b"official 2"}
    assert patches(engine) == {**official, "003": b"A", "004": b"B", "005": b"C"}
    engine.disable_mod("B")
    assert patches(engine) == {**official, "003": b"A", "004": b"C"}
    engine.enable_mod("B")
    assert patches(engine) == {**official, "003": b"A", "004": b"B", "005": b"C"}
    engine.uninstall("A")
    assert patches(engine) == {**official, "003": b"B", "004": b"C"}
    assert not list(engine.game_root.glob(".lsmm*"))


def test_game_update_that_replaces_a_mod_pak(engine, tmp_path):
    engine.install(make_zip(tmp_path / "A.zip", {"a.pak": "mod a"}))
    engine.install(make_zip(tmp_path / "B.zip", {"b.pak": "mod b"}))
    # Steam writes its new patch into the same file, in place.
    with (engine.game_root / PATCH.format(3)).open("wb") as f:
        f.write(b"official update 3")
    assert active(engine) == {"A": False, "B": True}
    assert any("A: its pak file was replaced" in w for w in engine.verify())
    engine.enable_mod("A")
    assert patches(engine) == {
        "001": b"official 1", "002": b"official 2", "003": b"official update 3",
        "004": b"mod a", "005": b"mod b"}
    engine.uninstall("A")
    engine.uninstall("B")
    assert patches(engine)["003"] == b"official update 3" and len(patches(engine)) == 3


def test_reinstall_replaces_the_pak(engine, tmp_path):
    engine.install(make_zip(tmp_path / "A.zip", {"a.pak": "old", "natives/STM/gone": "x"}))
    engine.install(make_zip(tmp_path / "A.zip", {"a.pak": "new"}))
    assert patches(engine)["003"] == b"new" and len(patches(engine)) == 3
    assert not (engine.game_root / "natives/STM/gone").exists()


def test_batch_toggle(engine, tmp_path):
    for name in ("A", "B"):
        engine.install(make_zip(tmp_path / f"{name}.zip", {"x.pak": name}))
    assert engine.set_mods_active(["A", "B"], False) == {}
    assert len(patches(engine)) == 2
    assert list(engine.set_mods_active(["A", "nope"], True)) == ["nope"]
    assert patches(engine)["003"] == b"A"


# ── Conflicts ────────────────────────────────────────────────────────────────

def test_shared_files_go_back_to_the_other_mod(engine, tmp_path):
    engine.install(make_zip(tmp_path / "A.zip", {"natives/STM/f": "A"}))
    second = make_zip(tmp_path / "B.zip", {"natives/STM/f": "B"})
    with pytest.raises(ConflictError) as error:
        engine.install(second)
    assert error.value.conflicts == [("natives/STM/f", "A")]
    assert active(engine) == {"A": True}
    engine.install(second, force=True)
    target = engine.game_root / "natives/STM/f"
    assert target.read_text() == "B"
    engine.disable_mod("B")
    assert target.read_text() == "A"
    engine.enable_mod("B")
    assert target.read_text() == "B"
    engine.uninstall("B")
    assert target.read_text() == "A"


def test_unmanaged_file_is_backed_up_and_restored(engine, tmp_path):
    target = engine.game_root / "natives/STM/f"
    target.parent.mkdir(parents=True)
    target.write_text("mine")
    archive = make_zip(tmp_path / "A.zip", {"natives/STM/f": "A"})
    with pytest.raises(ConflictError):
        engine.install(archive)
    engine.install(archive, force=True)
    assert target.read_text() == "A"
    engine.uninstall("A")
    assert target.read_text() == "mine"


def test_script_settings_survive(engine, tmp_path):
    archive = make_zip(tmp_path / "S.zip", {
        "reframework/autorun/s.lua": "x", "reframework/data/s.json": "default"})
    engine.install(archive)
    settings = engine.game_root / "reframework/data/s.json"
    settings.unlink()
    settings.write_text("changed in game")
    engine.disable_mod("S")
    engine.enable_mod("S")
    engine.install(archive)
    assert settings.read_text() == "changed in game"


def test_verify_names_the_loose_file_loader(engine, tmp_path):
    (engine.game_root / "dinput8.dll").write_bytes(b"MZ")
    engine.install(make_zip(tmp_path / "A.zip", {"natives/STM/f": "A"}))
    assert any("LooseFileLoader" in w for w in engine.verify())
    (engine.game_root / "re2_fw_config.txt").write_text("LooseFileLoader_Enabled=true\n")
    assert engine.verify() == []
