"""Manifest split per game (issue #79)."""
import json

from lsmm.core import installer
from lsmm.core.installer import (
    load_manifest, load_raw_manifest, record_install, remove_from_manifest, save_manifest,
)

LEGACY = {
    "SkyUI": {"files": ["/g/skyui.esp"], "game": "skyrimse", "nexus": {"mod_id": 12604}},
    "Common": {"files": ["/g/a"], "game": "skyrimse"},
    "Common2": {"files": ["/v/b"], "game": "valheim"},
    "Ancient": {"files": ["/old/file"]},          # from before the "game" field
    "NoneGame": {"files": [], "game": None},
}


def write_legacy(lsmm_data, data=LEGACY):
    installer.MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
    installer.MANIFEST_PATH.write_text(json.dumps(data))


def test_legacy_manifest_is_migrated_without_losing_entries(lsmm_data):
    write_legacy(lsmm_data)
    raw = load_raw_manifest()
    assert raw["format"] == 2
    assert set(raw["games"]) == {"skyrimse", "valheim"}
    assert raw["games"]["skyrimse"]["SkyUI"] == LEGACY["SkyUI"]
    assert set(raw["unassigned"]) == {"Ancient", "NoneGame"}
    migrated = {**raw["unassigned"]}
    for game in raw["games"].values():
        migrated.update(game)
    assert migrated == LEGACY
    backup = installer.MANIFEST_PATH.with_name("installed_mods.json.v1.bak")
    assert json.loads(backup.read_text()) == LEGACY
    assert json.loads(installer.MANIFEST_PATH.read_text()) == raw


def test_migration_runs_once_and_keeps_first_backup(lsmm_data):
    write_legacy(lsmm_data)
    load_raw_manifest()
    record_install("New", lsmm_data / "n.zip", [], game_slug="skyrimse")
    load_raw_manifest()
    backup = installer.MANIFEST_PATH.with_name("installed_mods.json.v1.bak")
    assert json.loads(backup.read_text()) == LEGACY


def test_same_mod_name_in_two_games_does_not_collide(lsmm_data):
    record_install("Shared", lsmm_data / "a.zip", [lsmm_data / "sky/a"], game_slug="skyrimse")
    record_install("Shared", lsmm_data / "b.zip", [lsmm_data / "val/b"], game_slug="valheim")
    assert load_manifest("skyrimse")["Shared"]["archive"].endswith("a.zip")
    assert load_manifest("valheim")["Shared"]["archive"].endswith("b.zip")
    remove_from_manifest("Shared", "skyrimse")
    assert "Shared" not in load_manifest("skyrimse")
    assert "Shared" in load_manifest("valheim")


def test_each_game_sees_only_its_own_mods_plus_unassigned(lsmm_data):
    write_legacy(lsmm_data)
    assert set(load_manifest("skyrimse")) == {"SkyUI", "Common", "Ancient", "NoneGame"}
    assert set(load_manifest("valheim")) == {"Common2", "Ancient", "NoneGame"}
    assert set(load_manifest("rimworld")) == {"Ancient", "NoneGame"}
    assert set(load_manifest(None)) == {"Ancient", "NoneGame"}


def test_saving_one_game_leaves_unassigned_entries_alone(lsmm_data):
    write_legacy(lsmm_data)
    record_install("Fresh", lsmm_data / "f.zip", [], game_slug="valheim")
    raw = load_raw_manifest()
    assert set(raw["unassigned"]) == {"Ancient", "NoneGame"}
    assert set(raw["games"]["valheim"]) == {"Common2", "Fresh"}


def test_changed_unassigned_entry_moves_to_that_game(lsmm_data):
    write_legacy(lsmm_data)
    manifest = load_manifest("skyrimse")
    manifest["Ancient"]["nexus"] = {"mod_id": 1}
    save_manifest(manifest, "skyrimse")
    raw = load_raw_manifest()
    assert "Ancient" not in raw["unassigned"]
    assert raw["games"]["skyrimse"]["Ancient"]["nexus"] == {"mod_id": 1}
    assert "Ancient" not in load_manifest("valheim")


def test_uninstalling_an_unassigned_mod_removes_it_everywhere(lsmm_data):
    write_legacy(lsmm_data)
    removed = remove_from_manifest("Ancient", "valheim")
    assert removed == LEGACY["Ancient"]
    assert "Ancient" not in load_raw_manifest()["unassigned"]
    assert "Ancient" not in load_manifest("skyrimse")


def test_removing_the_last_mod_drops_the_game_key(lsmm_data):
    record_install("Only", lsmm_data / "o.zip", [], game_slug="rimworld")
    remove_from_manifest("Only", "rimworld")
    assert "rimworld" not in load_raw_manifest()["games"]


def test_write_is_atomic(lsmm_data):
    record_install("A", lsmm_data / "a.zip", [], game_slug="g")
    assert not installer.MANIFEST_PATH.with_name("installed_mods.json.tmp").exists()


def test_loading_does_not_follow_a_symlinked_game_file_into_staging(lsmm_data, tmp_path):
    """A mod deployed over a framework file must not rewrite the framework's entry."""
    game_file = tmp_path / "game/red4ext/RED4ext.dll"
    staged = tmp_path / "staging/OtherMod/red4ext/RED4ext.dll"
    staged.parent.mkdir(parents=True)
    staged.write_text("x")
    record_install("RED4ext", tmp_path / "r.zip", [game_file], game_slug="cyberpunk_2077")
    game_file.parent.mkdir(parents=True, exist_ok=True)
    game_file.symlink_to(staged)
    assert load_manifest("cyberpunk_2077")["RED4ext"]["files"] == [str(game_file.parent.resolve() / game_file.name)]
