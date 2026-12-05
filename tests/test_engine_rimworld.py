"""RimWorld engine tests (issue #90): install, uninstall, activation, load order."""
import zipfile
from pathlib import Path

import pytest

from lsmm.core import staging
from lsmm.core.installer import ConflictError, load_manifest
from lsmm.engines import rimworld
from lsmm.engines.rimworld import RimWorldEngine

MODSCONFIG = """<?xml version="1.0" encoding="utf-8"?>
<ModsConfigData>
  <version>1.5</version>
  <activeMods>
    <li>ludeon.rimworld</li>
  </activeMods>
</ModsConfigData>
"""


def about_xml(pkg: str, name: str) -> str:
    return f"<ModMetaData><packageId>{pkg}</packageId><name>{name}</name></ModMetaData>"


def make_mod_zip(path: Path, folder: str | None, pkg: str, name: str, extra: dict | None = None) -> Path:
    prefix = f"{folder}/" if folder else ""
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(f"{prefix}About/About.xml", about_xml(pkg, name))
        z.writestr(f"{prefix}Defs/Things.xml", "<Defs/>")
        for rel, data in (extra or {}).items():
            z.writestr(f"{prefix}{rel}", data)
    return path


@pytest.fixture()
def modsconfig(tmp_path, monkeypatch) -> Path:
    path = tmp_path / "unity" / "ModsConfig.xml"
    path.parent.mkdir(parents=True)
    path.write_text(MODSCONFIG)
    monkeypatch.setattr(rimworld, "MODSCONFIG_PATH", path)
    return path


@pytest.fixture()
def engine(tmp_path, monkeypatch, lsmm_data, modsconfig) -> RimWorldEngine:
    monkeypatch.setattr(rimworld, "find_library_for_app", lambda _: tmp_path / "steam")
    return RimWorldEngine({"steam_app_id": "294100", "install_subdir": "RimWorld", "slug": "rimworld"})


def active_ids() -> list[str]:
    return rimworld._get_active_package_ids()


# ── Helpers ──────────────────────────────────────────────────────────────────

def test_read_about_missing_falls_back_to_folder(tmp_path):
    assert rimworld._read_about(tmp_path / "SomeMod") == {"packageId": "somemod", "name": "SomeMod"}


def test_read_about_lowercases_package_id(tmp_path):
    mod = tmp_path / "Mod"
    (mod / "About").mkdir(parents=True)
    (mod / "About" / "About.xml").write_text(about_xml(" Author.CoolMod ", " Cool Mod "))
    assert rimworld._read_about(mod) == {"packageId": "author.coolmod", "name": "Cool Mod"}


def test_read_about_broken_xml_falls_back(tmp_path):
    mod = tmp_path / "Broken"
    (mod / "About").mkdir(parents=True)
    (mod / "About" / "About.xml").write_text("<ModMetaData><packageId>")
    assert rimworld._read_about(mod)["packageId"] == "broken"


def test_active_ids_empty_without_modsconfig(tmp_path, monkeypatch):
    monkeypatch.setattr(rimworld, "MODSCONFIG_PATH", tmp_path / "missing.xml")
    assert rimworld._get_active_package_ids() == []


def test_read_modsconfig_missing_raises(tmp_path, monkeypatch):
    monkeypatch.setattr(rimworld, "MODSCONFIG_PATH", tmp_path / "missing.xml")
    with pytest.raises(FileNotFoundError):
        rimworld._read_modsconfig()


def test_read_modsconfig_creates_active_mods_element(modsconfig):
    modsconfig.write_text("<ModsConfigData><version>1.5</version></ModsConfigData>")
    _, active = rimworld._read_modsconfig()
    assert active.tag == "activeMods"


def test_find_mod_root_variants(engine, tmp_path):
    flat = tmp_path / "flat"
    (flat / "About").mkdir(parents=True)
    (flat / "About" / "About.xml").write_text(about_xml("a.b", "A"))
    assert engine._find_mod_root(flat) == flat

    nested = tmp_path / "nested"
    (nested / "CoolMod" / "About").mkdir(parents=True)
    (nested / "CoolMod" / "About" / "About.xml").write_text(about_xml("a.b", "A"))
    assert engine._find_mod_root(nested) == nested / "CoolMod"

    unknown = tmp_path / "unknown"
    (unknown / "x").mkdir(parents=True)
    (unknown / "y").mkdir()
    assert engine._find_mod_root(unknown) == unknown


# ── Install (staged, default) ────────────────────────────────────────────────

def test_install_staged_deploys_symlink_records_and_activates(engine, tmp_path, lsmm_data):
    archive = make_mod_zip(tmp_path / "CoolMod.zip", "CoolMod", "Author.CoolMod", "Cool Mod")
    engine.install(archive, "CoolMod")

    link = engine.mods_dir / "CoolMod"
    assert link.is_symlink()
    assert (link / "About" / "About.xml").exists()
    assert staging.is_staged("rimworld", "CoolMod")
    assert "author.coolmod" in active_ids()

    entry = load_manifest("rimworld")["CoolMod"]
    assert entry["game"] == "rimworld"
    assert entry["staged"] is True
    assert Path(entry["archive_cache"]).exists()


def test_install_twice_is_conflict_without_force(engine, tmp_path):
    archive = make_mod_zip(tmp_path / "CoolMod.zip", "CoolMod", "author.coolmod", "Cool Mod")
    engine.install(archive, "CoolMod")
    with pytest.raises(ConflictError):
        engine.install(archive, "CoolMod")
    engine.install(archive, "CoolMod", force=True)  # force replaces
    assert (engine.mods_dir / "CoolMod").is_symlink()
    assert active_ids().count("author.coolmod") == 1


def test_install_does_not_duplicate_active_entry(engine, tmp_path, modsconfig):
    modsconfig.write_text(MODSCONFIG.replace("ludeon.rimworld", "ludeon.rimworld</li><li>Author.CoolMod"))
    archive = make_mod_zip(tmp_path / "m.zip", None, "author.coolmod", "Cool Mod")
    engine.install(archive, "CoolMod")
    assert [i.lower() for i in active_ids()].count("author.coolmod") == 1


def test_install_without_modsconfig_still_installs(engine, tmp_path, modsconfig):
    modsconfig.unlink()
    archive = make_mod_zip(tmp_path / "m.zip", "M", "a.m", "M")
    engine.install(archive, "M")
    assert (engine.mods_dir / "M").exists()
    assert not modsconfig.exists()


# ── Install (copy mode) ──────────────────────────────────────────────────────

def test_install_copy_mode(engine, tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "supports_staging", False)
    archive = make_mod_zip(tmp_path / "m.zip", "CopyMod", "a.copymod", "Copy Mod")
    engine.install(archive, "CopyMod")
    dest = engine.mods_dir / "CopyMod"
    assert dest.is_dir() and not dest.is_symlink()
    files = load_manifest("rimworld")["CopyMod"]["files"]
    assert any(f.endswith("About.xml") for f in files)
    assert "a.copymod" in active_ids()


# ── Uninstall ────────────────────────────────────────────────────────────────

def test_uninstall_staged(engine, tmp_path):
    archive = make_mod_zip(tmp_path / "m.zip", "CoolMod", "author.coolmod", "Cool Mod")
    engine.install(archive, "CoolMod")
    engine.uninstall("CoolMod")
    assert not (engine.mods_dir / "CoolMod").exists()
    assert not staging.is_staged("rimworld", "CoolMod")
    assert "author.coolmod" not in active_ids()
    assert "CoolMod" not in load_manifest("rimworld")
    assert "ludeon.rimworld" in active_ids()


def test_uninstall_copy_mode_removes_folder(engine, tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "supports_staging", False)
    archive = make_mod_zip(tmp_path / "m.zip", "CopyMod", "a.copymod", "Copy Mod")
    engine.install(archive, "CopyMod")
    engine.uninstall("CopyMod")
    assert not (engine.mods_dir / "CopyMod").exists()
    assert "CopyMod" not in load_manifest("rimworld")
    assert "a.copymod" not in active_ids()


def test_uninstall_untracked_folder(engine):
    mod = engine.mods_dir / "Manual"
    (mod / "About").mkdir(parents=True)
    (mod / "About" / "About.xml").write_text(about_xml("x.manual", "Manual"))
    engine._activate_package("x.manual")
    engine.uninstall("Manual")
    assert not mod.exists()
    assert "x.manual" not in active_ids()


def test_uninstall_unknown_is_noop(engine):
    engine.uninstall("Nope")  # must not raise


def test_uninstall_keeps_manifest_when_delete_fails(engine, tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "supports_staging", False)
    archive = make_mod_zip(tmp_path / "m.zip", "Stuck", "a.stuck", "Stuck")
    engine.install(archive, "Stuck")
    real_unlink = Path.unlink

    def failing_unlink(self, *a, **kw):
        if self.name == "Things.xml":
            raise PermissionError("busy")
        return real_unlink(self, *a, **kw)

    monkeypatch.setattr(Path, "unlink", failing_unlink)
    engine.uninstall("Stuck")
    assert "Stuck" in load_manifest("rimworld")


# ── List ─────────────────────────────────────────────────────────────────────

def test_list_mods_empty_without_mods_dir(engine):
    assert engine.list_mods() == []


def test_list_mods_tracked_and_untracked(engine, tmp_path):
    engine.install(make_mod_zip(tmp_path / "a.zip", "ModA", "a.moda", "Mod A"), "ModA")
    manual = engine.mods_dir / "Manual"
    (manual / "About").mkdir(parents=True)
    (manual / "About" / "About.xml").write_text(about_xml("x.manual", "Manual Mod"))

    mods = {m["name"]: m for m in engine.list_mods()}
    assert mods["ModA"]["active"] is True
    assert mods["ModA"]["display"] == "Mod A"
    assert "untracked" not in mods["ModA"]
    assert mods["Manual"]["active"] is False
    assert mods["Manual"]["untracked"] is True
    # profiles/collections filter on "kind" (apply_profile used to KeyError on RimWorld)
    assert {m["kind"] for m in mods.values()} == {"mod"}


def test_list_mods_ignores_other_games(engine, tmp_path):
    from lsmm.core.installer import record_install
    engine.mods_dir.mkdir(parents=True)
    record_install("Other", tmp_path / "x.zip", [], game_slug="skyrimse")
    assert engine.list_mods() == []


# ── Activation and load order ────────────────────────────────────────────────

def test_disable_and_enable(engine, tmp_path):
    engine.install(make_mod_zip(tmp_path / "a.zip", "ModA", "a.moda", "Mod A"), "ModA")
    engine.disable_mod("ModA")
    assert "a.moda" not in active_ids()
    engine.enable_mod("ModA")
    assert "a.moda" in active_ids()


def test_enable_untracked_by_folder_name(engine):
    mod = engine.mods_dir / "Manual"
    (mod / "About").mkdir(parents=True)
    (mod / "About" / "About.xml").write_text(about_xml("x.manual", "Manual"))
    engine.enable_mod("Manual")
    assert "x.manual" in active_ids()


def test_enable_unknown_mod_is_noop(engine, modsconfig):
    before = modsconfig.read_text()
    engine.enable_mod("Ghost")
    engine.disable_mod("Ghost")
    assert modsconfig.read_text() == before


def test_set_and_get_load_order(engine):
    engine.set_load_order(["ludeon.rimworld", "b.mod", "a.mod"])
    assert engine.get_load_order() == ["ludeon.rimworld", "b.mod", "a.mod"]


def test_set_load_order_without_modsconfig_is_noop(engine, modsconfig):
    modsconfig.unlink()
    engine.set_load_order(["a"])
    assert not modsconfig.exists()
