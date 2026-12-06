""""Enable All" / "Disable All" for the Mods tab, across engines."""
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest

from lsmm.core import installer
from lsmm.core.bulk_toggle import BulkToggleResult, bulk_targets, set_all_mods_active
from lsmm.engines import bepinex, rimworld
from lsmm.engines.base import BaseEngine
from lsmm.engines.bepinex import BepInExEngine
from lsmm.engines.rimworld import RimWorldEngine


def hard_linked(path: Path) -> bool:
    """A deploy_mod deployment: a regular file sharing its staged inode."""
    return path.is_file() and not path.is_symlink() and path.stat().st_nlink > 1


class FakeEngine(BaseEngine):
    has_activation_toggle = True
    framework_name = "Loader"

    def __init__(self, mods, broken=()):
        super().__init__({"slug": "fake"})
        self.mods = {m["name"]: m for m in mods}
        self.broken = set(broken)
        self.calls = []

    def detect_paths(self):
        return {}

    def install(self, *a, **k):
        raise NotImplementedError

    def uninstall(self, mod_name):
        raise NotImplementedError

    def list_mods(self):
        return [dict(m) for m in self.mods.values()]

    def _set(self, name, active):
        self.calls.append((name, active))
        if name in self.broken:
            raise RuntimeError("disk on fire")
        self.mods[name]["active"] = active

    def enable_mod(self, name):
        self._set(name, True)

    def disable_mod(self, name):
        self._set(name, False)


def fake_mods():
    return [
        {"name": "Loader", "active": True, "kind": "mod"},
        {"name": "Fw", "active": True, "kind": "framework"},
        {"name": "Alpha", "active": True, "kind": "mod"},
        {"name": "beta", "active": False, "kind": "mod"},
        {"name": "Gamma", "active": True, "kind": "unmanaged"},
    ]


def test_disable_all_skips_frameworks_and_already_disabled():
    engine = FakeEngine(fake_mods())
    result = set_all_mods_active(engine, False)
    assert result.changed == ["Alpha", "Gamma"]
    assert sorted(result.protected) == ["Fw", "Loader"]
    assert ("Fw", False) not in engine.calls and ("Loader", False) not in engine.calls
    assert ("beta", False) not in engine.calls
    assert engine.mods["Fw"]["active"] and engine.mods["Loader"]["active"]
    assert result.summary() == "✓ 2 mods disabled"


def test_enable_all_turns_on_only_inactive_mods():
    engine = FakeEngine(fake_mods())
    result = set_all_mods_active(engine, True)
    assert result.changed == ["beta"]
    assert engine.calls == [("beta", True)]
    assert result.summary() == "✓ 1 mod enabled"


def test_one_failure_does_not_stop_the_rest():
    engine = FakeEngine(fake_mods(), broken={"Alpha"})
    result = set_all_mods_active(engine, False)
    assert result.changed == ["Gamma"]
    assert list(result.failed) == ["Alpha"]
    assert not engine.mods["Gamma"]["active"]
    assert result.summary() == "⚠ 1 disabled, 1 failed: Alpha (disk on fire)"


def test_search_query_limits_targets():
    engine = FakeEngine(fake_mods())
    targets, _ = bulk_targets(engine, False, query="gam")
    assert targets == ["Gamma"]


def test_nothing_to_do_message():
    engine = FakeEngine([{"name": "A", "active": True, "kind": "mod"}])
    result = set_all_mods_active(engine, True)
    assert result.changed == [] and engine.calls == []
    assert result.summary() == "All mods are already enabled"


def test_engine_batch_crash_marks_all_targets_failed():
    engine = FakeEngine(fake_mods())
    with patch.object(engine, "set_mods_active", side_effect=RuntimeError("boom")):
        result = set_all_mods_active(engine, False)
    assert sorted(result.failed) == ["Alpha", "Gamma"]
    assert result.changed == []


def test_summary_more_failures():
    result = BulkToggleResult(active=True, changed=["a"],
                              failed={"x": ValueError("1"), "y": ValueError("2")})
    assert result.summary() == "⚠ 1 enabled, 2 failed: x (1) (+1 more)"


# ── BepInEx: the framework stays on ──────────────────────────────────────────

def make_zip(path: Path, files: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return path


def test_bepinex_disable_all_keeps_framework(tmp_path, monkeypatch, lsmm_data):
    monkeypatch.setattr(bepinex, "find_library_for_app", lambda _: tmp_path / "steam")
    engine = BepInExEngine({"steam_app_id": "1", "install_subdir": "Game", "slug": "valheim"})
    (engine.game_root / "BepInEx" / "core").mkdir(parents=True)
    (engine.game_root / "run_bepinex.sh").write_text("#!/bin/sh\n")
    engine.install(make_zip(tmp_path / "P.zip", {"P.dll": b"dll"}), "P")
    engine.install(make_zip(tmp_path / "Q.zip", {"Q.dll": b"dll"}), "Q")
    (engine.plugins_dir / "Loose.dll").write_bytes(b"x")

    result = set_all_mods_active(engine, False)
    assert sorted(result.changed) == ["Loose", "P", "Q"]
    assert "BepInEx" in result.protected
    assert (engine.game_root / "BepInEx" / "core").is_dir()
    state = {m["name"]: m["active"] for m in engine.list_mods()}
    assert state == {"BepInEx": True, "P": False, "Q": False, "Loose": False}

    result = set_all_mods_active(engine, True)
    assert sorted(result.changed) == ["Loose", "P", "Q"]
    assert all(m["active"] for m in engine.list_mods())


# ── RimWorld: one ModsConfig.xml write, Harmony first ────────────────────────

MODSCONFIG = """<?xml version="1.0" encoding="utf-8"?>
<ModsConfigData>
  <version>1.5</version>
  <activeMods>
    <li>ludeon.rimworld</li>
  </activeMods>
</ModsConfigData>
"""


def rim_mod(path: Path, folder: str, pkg: str) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(f"{folder}/About/About.xml",
                   f"<ModMetaData><packageId>{pkg}</packageId><name>{folder}</name></ModMetaData>")
    return path


@pytest.fixture()
def rim_engine(tmp_path, monkeypatch, lsmm_data):
    path = tmp_path / "unity" / "ModsConfig.xml"
    path.parent.mkdir(parents=True)
    path.write_text(MODSCONFIG)
    monkeypatch.setattr(rimworld, "MODSCONFIG_PATH", path)
    monkeypatch.setattr(rimworld, "find_library_for_app", lambda _: tmp_path / "steam")
    return RimWorldEngine({"steam_app_id": "294100", "install_subdir": "RimWorld", "slug": "rimworld"})


def test_rimworld_disable_then_enable_all_keeps_core_and_puts_harmony_first(rim_engine, tmp_path):
    for folder, pkg in [("AMod", "a.mod"), ("Harmony", "brrainz.harmony"), ("ZMod", "z.mod")]:
        rim_engine.install(rim_mod(tmp_path / f"{folder}.zip", folder, pkg), folder)

    result = set_all_mods_active(rim_engine, False)
    assert sorted(result.changed) == ["AMod", "Harmony", "ZMod"] and not result.failed
    assert rimworld._get_active_package_ids() == ["ludeon.rimworld"]

    result = set_all_mods_active(rim_engine, True)
    assert not result.failed
    assert rimworld._get_active_package_ids() == [
        "ludeon.rimworld", "brrainz.harmony", "a.mod", "z.mod",
    ]


# ── RED4: RED4ext untouched, REDmod compiled once, conflicts reported ────────

@pytest.fixture()
def red4(tmp_path, monkeypatch):
    from lsmm.engines.red4 import RED4Engine
    monkeypatch.setattr("lsmm.engines.red4.find_library_for_app", lambda _: tmp_path)
    monkeypatch.setattr("lsmm.core.staging.STAGING_ROOT", tmp_path / "staging")
    monkeypatch.setattr(installer, "MANIFEST_PATH", tmp_path / "manifest.json")
    monkeypatch.setattr(installer, "ARCHIVES_DIR", tmp_path / "archives")
    monkeypatch.setattr(installer, "BACKUPS_DIR", tmp_path / "backups")
    return RED4Engine({
        "slug": "cyberpunk_2077", "name": "Cyberpunk 2077", "steam_app_id": "1091500",
        "install_subdir": "Cyberpunk 2077", "game_exe": "bin/x64/Cyberpunk2077.exe",
        "engine": "red4", "red4ext": {"github_repo": "WopsS/RED4ext"},
        "redmod": {"executable": "tools/redmod/bin/redMod.exe"},
    })


def install_red4_mods(engine, tmp_path):
    with patch.object(engine, "compile_redmods"):
        engine.install(make_zip(tmp_path / "r1.zip", {"info.json": b"{}", "archives/a.archive": b"1"}),
                       mod_name="RedOne", staging=True)
        engine.install(make_zip(tmp_path / "r2.zip", {"info.json": b"{}", "archives/b.archive": b"2"}),
                       mod_name="RedTwo", staging=True)
        engine.install(make_zip(tmp_path / "x.zip", {"Plain.archive": b"x"}),
                       mod_name="Plain", staging=True)


def test_red4_disable_and_enable_all_compile_redmods_once(red4, tmp_path):
    install_red4_mods(red4, tmp_path)
    with patch.object(red4, "compile_redmods") as compile_redmods:
        result = set_all_mods_active(red4, False)
    assert sorted(result.changed) == ["Plain", "RedOne", "RedTwo"] and not result.failed
    compile_redmods.assert_called_once_with()
    assert not (red4.game_root / "archive/pc/mod/Plain.archive").exists()
    assert not (red4.game_root / "mods/RedOne/info.json").exists()

    with patch.object(red4, "compile_redmods") as compile_redmods:
        result = set_all_mods_active(red4, True)
    assert sorted(result.changed) == ["Plain", "RedOne", "RedTwo"] and not result.failed
    compile_redmods.assert_called_once_with()
    assert hard_linked(red4.game_root / "mods/RedTwo/info.json")


def test_red4_failed_compile_rolls_back_only_redmods(red4, tmp_path):
    install_red4_mods(red4, tmp_path)
    with patch.object(red4, "compile_redmods", side_effect=[RuntimeError("no protontricks"), None]):
        result = set_all_mods_active(red4, False)
    assert result.changed == ["Plain"]
    assert sorted(result.failed) == ["RedOne", "RedTwo"]
    assert hard_linked(red4.game_root / "mods/RedOne/info.json")
    assert not (red4.game_root / "archive/pc/mod/Plain.archive").exists()


def test_red4_never_touches_red4ext(red4):
    failures = red4.set_mods_active(["RED4ext"], False)
    assert "RED4ext" in failures


def test_bethesda_leaves_script_extender_dlls_alone():
    from lsmm.engines.bethesda import BethesdaEngine
    assert {"framework", "se_plugin"} <= BethesdaEngine.bulk_toggle_skip_kinds
    assert "unmanaged" not in BethesdaEngine.bulk_toggle_skip_kinds


def test_red4_nexus_copy_of_red4ext_is_treated_as_framework(red4, tmp_path):
    install_red4_mods(red4, tmp_path)
    with patch.object(red4, "compile_redmods"):
        archive = make_zip(tmp_path / "fw.zip", {
            "red4ext/RED4ext.dll": b"dll", "bin/x64/winmm.dll": b"proxy",
        })
        red4.install(archive, mod_name="RED4ext 2380 1.31.1", staging=True)
    kinds = {m["name"]: m["kind"] for m in red4.list_mods()}
    assert kinds["RED4ext 2380 1.31.1"] == "framework" and kinds["Plain"] == "mod"
    with patch.object(red4, "compile_redmods"):
        result = set_all_mods_active(red4, False)
    assert "RED4ext 2380 1.31.1" in result.protected and not result.failed
    assert (red4.game_root / "red4ext/RED4ext.dll").exists()


def test_red4_bulk_reports_progress_and_state_sticks(red4, tmp_path):
    install_red4_mods(red4, tmp_path)
    seen = []
    with patch.object(red4, "compile_redmods"):
        set_all_mods_active(red4, False, on_progress=lambda d, t: seen.append((d, t)))
        assert not any(m["active"] for m in red4.list_mods())
        set_all_mods_active(red4, True)
    assert seen == [(1, 3), (2, 3), (3, 3)]
    assert all(m["active"] for m in red4.list_mods())


def test_generic_engine_reports_progress():
    engine = FakeEngine(fake_mods())
    seen = []
    set_all_mods_active(engine, False, on_progress=lambda d, t: seen.append((d, t)))
    assert seen == [(1, 2), (2, 2)]
