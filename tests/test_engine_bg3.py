"""Baldur's Gate 3 engine (#38)."""
import io
import json
import zipfile

import pytest

from lsmm.core import github_release, net
from lsmm.core.installer import ArchiveVariantsError, ConflictError, load_manifest
from lsmm.core.utils import load_engine
from lsmm.engines import bg3
from lsmm.engines.bg3 import BG3Engine
from tests.test_larian import MODSETTINGS, make_pak, mod_pak, uuid


def make_zip(path, files):
    with zipfile.ZipFile(path, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return path


@pytest.fixture()
def engine(tmp_path, monkeypatch, lsmm_data):
    monkeypatch.setattr(bg3, "find_library_for_app", lambda _: tmp_path / "steam")
    monkeypatch.setattr(bg3, "NATIVE_DATA_DIR", tmp_path / "native")
    monkeypatch.setattr(BG3Engine, "ensure_wine_dll_overrides", lambda self: None)
    monkeypatch.setattr(BG3Engine, "remove_wine_dll_overrides", lambda self: False)
    result = BG3Engine({"steam_app_id": "1086940", "install_subdir": "Baldurs Gate 3",
                        "slug": "baldurs_gate_3", "proton": True})
    (result.game_root / "bin").mkdir(parents=True)
    (result.game_root / "bin/bg3.exe").write_bytes(b"MZ")
    result.modsettings_path.parent.mkdir(parents=True)
    result.modsettings_path.write_text(MODSETTINGS)
    return result


def install(engine, tmp_path, name, n, deps=(), **kwargs):
    archive = make_zip(tmp_path / f"{name}.zip", {f"{name}.pak": mod_pak(n, name, deps), "info.json": "{}"})
    engine.install(archive, **kwargs)


def active(engine):
    return {m["name"]: m["active"] for m in engine.list_mods()}


def paks(engine):
    return sorted(p.name for p in engine.mods_dir.glob("*.pak"))


def test_bundled_profile_and_paths(engine):
    assert isinstance(load_engine("baldurs_gate_3"), BG3Engine)
    assert str(engine.mods_dir).endswith(
        "compatdata/1086940/pfx/drive_c/users/steamuser/AppData/Local/"
        "Larian Studios/Baldur's Gate 3/Mods")


def test_native_build_uses_its_own_folder(engine, tmp_path):
    (engine.game_root / "bin/bg3.exe").unlink()
    (tmp_path / "native").mkdir()
    native = BG3Engine(engine.profile)
    assert native.is_native and native.mods_dir == tmp_path / "native/Mods"
    assert not native.needs_wine_dll_overrides()
    with pytest.raises(RuntimeError, match="Compatibility"):
        native.setup_framework()


def test_install_toggle_uninstall(engine, tmp_path):
    install(engine, tmp_path, "A", 1)
    install(engine, tmp_path, "B", 2)
    assert paks(engine) == ["A.pak", "B.pak"] and engine.get_load_order() == ["A", "B"]
    engine.disable_mod("A")
    assert paks(engine) == ["B.pak"] and active(engine) == {"A": False, "B": True}
    engine.enable_mod("A")
    assert engine.get_load_order() == ["B", "A"]
    engine.uninstall("B")
    engine.uninstall("A")
    assert paks(engine) == [] and engine.get_load_order() == [] and engine.list_mods() == []


def test_first_start_is_required(engine, tmp_path):
    engine.modsettings_path.unlink()
    with pytest.raises(RuntimeError, match="once"):
        install(engine, tmp_path, "A", 1)
    assert paks(engine) == [] and load_manifest(engine.game_slug) == {}
    assert "once" in engine.verify()[0]


def test_load_order_is_saved(engine, tmp_path):
    for n, name in enumerate("ABC", 1):
        install(engine, tmp_path, name, n)
    engine.set_load_order(["C", "A", "unknown"])
    assert engine.get_load_order() == ["C", "A", "B"]
    engine.move_mod("B", 0)
    assert engine.get_load_order() == ["B", "C", "A"]


def test_library_goes_in_front_of_its_users(engine, tmp_path):
    install(engine, tmp_path, "User", 1, deps=[("Lib", uuid(2))])
    assert "User needs other mods" in engine.verify()[0]
    install(engine, tmp_path, "Lib", 2)
    assert engine.get_load_order() == ["Lib", "User"] and engine.verify() == []


def test_override_pak_needs_no_entry(engine, tmp_path):
    engine.install(make_zip(tmp_path / "O.zip", {"O.pak": make_pak({"Public/x": b"x"})}))
    assert active(engine) == {"O": True} and engine.get_load_order() == []
    engine.disable_mod("O")
    assert active(engine) == {"O": False} and paks(engine) == []


def test_update_keeps_the_position(engine, tmp_path):
    install(engine, tmp_path, "A", 1)
    install(engine, tmp_path, "B", 2)
    install(engine, tmp_path, "A", 1)
    assert engine.get_load_order() == ["A", "B"]


def test_alternatives_and_wrong_archives(engine, tmp_path):
    archive = make_zip(tmp_path / "V.zip", {
        "Light/V.pak": mod_pak(1, "V"), "Full/V.pak": mod_pak(1, "V")})
    with pytest.raises(ArchiveVariantsError) as error:
        engine.install(archive)
    assert error.value.variants == ["Full", "Light"]
    engine.install(archive, variant="Full")
    assert load_manifest(engine.game_slug)["V"]["variant"] == "Full"
    for files, message in (
        ({"Data/x.txt": "x"}, "No .pak"), ({"DWrite.dll": "x"}, "Engine tab"),
        ({"x.pak": "junk"}, "not a valid"),
    ):
        with pytest.raises(ValueError, match=message):
            engine.install(make_zip(tmp_path / "bad.zip", files))
    assert active(engine) == {"V": True}


def test_same_module_in_two_mods(engine, tmp_path):
    install(engine, tmp_path, "Old", 1)
    with pytest.raises(ConflictError):
        install(engine, tmp_path, "New", 1)
    install(engine, tmp_path, "New", 1, force=True)
    assert active(engine) == {"Old": False, "New": True} and paks(engine) == ["New.pak"]
    with pytest.raises(ConflictError):
        engine.enable_mod("Old")
    engine.uninstall("Old")
    assert engine.get_load_order() == ["New"]


def test_paks_from_elsewhere(engine, tmp_path):
    engine.mods_dir.mkdir()
    manual = engine.mods_dir / "Manual.pak"
    manual.write_bytes(mod_pak(7, "Manual"))
    assert active(engine) == {"Manual": False}
    engine.enable_mod("Manual")
    assert active(engine) == {"Manual": True} and engine.get_load_order() == ["Manual"]
    archive = make_zip(tmp_path / "Mine.zip", {"Manual.pak": mod_pak(7, "Manual")})
    with pytest.raises(ConflictError):
        engine.install(archive)
    engine.install(archive, force=True)
    engine.uninstall("Mine")
    assert manual.exists()  # restored
    engine.uninstall("Manual")
    assert not manual.exists()


def test_batch_toggle_reports_failures(engine, tmp_path):
    install(engine, tmp_path, "A", 1)
    install(engine, tmp_path, "B", 2)
    assert list(engine.set_mods_active(["A", "nope", "B"], False)) == ["nope"]
    assert engine.apply_mod_states({"A": True, "B": False}) == {}
    assert active(engine) == {"A": True, "B": False}


def test_script_extender(engine, tmp_path, monkeypatch):
    body = make_zip(tmp_path / "se.zip", {"DWrite.dll": b"MZ", "readme.txt": b""}).read_bytes()
    releases = [
        {"tag_name": "v33", "assets": [{"name": "BG3Extender.zip"}]},
        {"tag_name": "updater-20240430", "assets": [
            {"name": "BG3SE-Updater-20240430.zip", "browser_download_url": "https://example.invalid/x"}]}]

    class Response(io.BytesIO):
        headers = {}
    monkeypatch.setattr(net, "request", lambda *a, **k: json.dumps(releases).encode())
    monkeypatch.setattr(github_release.net, "urlopen", lambda *a, **k: Response(body))
    assert engine.setup_framework() == "updater-20240430"
    assert (engine.game_root / "bin/DWrite.dll").read_bytes() == b"MZ"
    assert engine.list_mods()[0] == {
        "name": "BG3 Script Extender", "active": True, "plugins": [], "kind": "framework",
        "nexus": {"source": "github", "version": "updater-20240430"}}
    engine.uninstall("BG3 Script Extender")
    assert engine.list_mods() == []
