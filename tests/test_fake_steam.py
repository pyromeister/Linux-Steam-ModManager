"""Path logic against a fake Steam installation under tmp_path (issue #94).

No Steam client, no games: the fixture builds the directory layout Steam
creates (libraryfolders.vdf, appmanifest_*.acf, common/, compatdata/) and
the tests exercise detection, game-root and Proton-prefix resolution, path
overrides and launch options end to end.
"""
import json
from pathlib import Path

import pytest

from lsmm.core import config
from lsmm.core.config import GamePaths

SKYRIM = 489830
BG3 = 1086940

LIBRARYFOLDERS = """"libraryfolders"
{{
\t"0"
\t{{
\t\t"path"\t\t"{root}"
\t\t"label"\t\t""
\t\t"apps"
\t\t{{
\t\t\t"{skyrim}"\t\t"1"
\t\t}}
\t}}
\t"1"
\t{{
\t\t"path"\t\t"{sd}"
\t\t"apps"
\t\t{{
\t\t\t"{bg3}"\t\t"1"
\t\t}}
\t}}
}}
"""

LOCALCONFIG = """"UserLocalConfigStore"
{
\t"Software"
\t{
\t\t"Valve"
\t\t{
\t\t\t"Steam"
\t\t\t{
\t\t\t\t"apps"
\t\t\t\t{
\t\t\t\t\t"489830"
\t\t\t\t\t{
\t\t\t\t\t\t"LastPlayed"\t\t"1700000000"
\t\t\t\t\t}
\t\t\t\t\t"1086940"
\t\t\t\t\t{
\t\t\t\t\t\t"LaunchOptions"\t\t"old %command%"
\t\t\t\t\t}
\t\t\t\t}
\t\t\t}
\t\t}
\t}
}
"""


class FakeSteam:
    def __init__(self, base: Path):
        self.root = base / "home/.local/share/Steam"
        self.sd = base / "sdcard"
        self.app_config = base / "home/.config/linux-mod-manager/config.json"

    def build(self):
        for lib in (self.root, self.sd):
            (lib / "steamapps/common").mkdir(parents=True)
        (self.root / "steamapps/libraryfolders.vdf").write_text(
            LIBRARYFOLDERS.format(root=self.root, sd=self.sd, skyrim=SKYRIM, bg3=BG3))
        self.add_game(self.root, SKYRIM, "Skyrim Special Edition")
        self.add_game(self.sd, BG3, "Baldurs Gate 3")
        userdata = self.root / "userdata/12345/config"
        userdata.mkdir(parents=True)
        (userdata / "localconfig.vdf").write_text(LOCALCONFIG)
        return self

    def add_game(self, lib: Path, app_id: int, folder: str):
        (lib / f"steamapps/appmanifest_{app_id}.acf").write_text(f'"AppState" {{ "appid" "{app_id}" }}')
        (lib / "steamapps/common" / folder / "Data").mkdir(parents=True)
        (lib / f"steamapps/compatdata/{app_id}/pfx/drive_c/users/steamuser").mkdir(parents=True)


@pytest.fixture()
def steam(tmp_path, monkeypatch) -> FakeSteam:
    fake = FakeSteam(tmp_path).build()
    flatpak = tmp_path / "home/.var/app/com.valvesoftware.Steam/data/Steam"
    monkeypatch.setattr(config, "_STEAM_CANDIDATES", [fake.root, flatpak])
    monkeypatch.setattr(config, "APP_CONFIG_PATH", fake.app_config)
    return fake


SKYRIM_PROFILE = {
    "name": "Skyrim Special Edition",
    "steam_app_id": SKYRIM,
    "install_subdir": "Skyrim Special Edition",
    "game_exe": "SkyrimSE.exe",
    "script_extender": {"name": "SKSE", "loader_exe": "skse64_loader.exe", "plugins_dir": "Data/SKSE/Plugins"},
}


# ── Steam root detection ─────────────────────────────────────────────────────

def test_single_install_is_detected(steam):
    assert config.get_steam_candidates() == [steam.root]
    assert config.get_steam_root() == steam.root


def test_native_and_flatpak_is_ambiguous(steam, tmp_path):
    (tmp_path / "home/.var/app/com.valvesoftware.Steam/data/Steam/steamapps").mkdir(parents=True)
    assert len(config.get_steam_candidates()) == 2
    assert config.get_steam_root() is None  # GUI must ask
    config.save_steam_root(steam.root)
    assert config.get_steam_root() == steam.root


def test_no_steam_at_all(steam, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "_STEAM_CANDIDATES", [tmp_path / "nowhere"])
    assert config.get_steam_root() is None
    assert config.find_library_for_app(SKYRIM) is None


def test_stale_saved_root_is_dropped(steam, tmp_path):
    config.save_steam_root(tmp_path / "removed-drive/Steam")
    assert config.get_steam_root() == steam.root
    assert "steam_root" not in json.loads(steam.app_config.read_text())


def test_corrupt_app_config_is_ignored(steam):
    steam.app_config.parent.mkdir(parents=True, exist_ok=True)
    steam.app_config.write_text("{ not json")
    assert config.get_steam_root() == steam.root


def test_app_config_is_private(steam):
    config.save_nexus_api_key("  secret  ")
    assert config.get_nexus_api_key() == "secret"
    assert steam.app_config.stat().st_mode & 0o777 == 0o600


# ── Libraries and game roots ─────────────────────────────────────────────────

def test_all_libraries_listed(steam):
    assert config.get_all_library_paths() == [steam.root, steam.sd]


def test_game_found_in_second_library(steam):
    assert config.find_library_for_app(SKYRIM) == steam.root
    assert config.find_library_for_app(BG3) == steam.sd
    assert config.find_library_for_app(str(BG3)) == steam.sd


def test_unknown_game_falls_back_to_root(steam):
    assert config.find_library_for_app(999999) == steam.root


def test_broken_libraryfolders_falls_back_to_root(steam):
    (steam.root / "steamapps/libraryfolders.vdf").write_bytes(b"\x00\xffgarbage")
    assert config.get_all_library_paths() == []
    assert config.find_library_for_app(SKYRIM) == steam.root
    assert config.find_library_for_app(BG3) == steam.root  # cannot know about the SD card


def test_missing_libraryfolders(steam):
    (steam.root / "steamapps/libraryfolders.vdf").unlink()
    assert config.find_library_for_app(SKYRIM) == steam.root


# ── GamePaths: game root, Proton prefix, script extender, overrides ──────────

def test_game_paths_resolve_into_fake_library(steam):
    paths = GamePaths(SKYRIM_PROFILE)
    game = steam.root / "steamapps/common/Skyrim Special Edition"
    pfx = steam.root / f"steamapps/compatdata/{SKYRIM}/pfx"
    assert paths.game_root == game
    assert paths.data_dir == game / "Data"
    assert paths.proton_prefix == pfx
    assert paths.plugins_txt == pfx / "drive_c/users/steamuser/AppData/Local/Skyrim Special Edition/Plugins.txt"
    assert paths.se_loader == game / "skse64_loader.exe"
    assert paths.se_plugins_dir == game / "Data/SKSE/Plugins"
    assert paths.on_microsd is False


def test_game_paths_on_second_library_use_its_compatdata(steam):
    profile = {"name": "Baldur's Gate 3", "steam_app_id": BG3, "install_subdir": "Baldurs Gate 3"}
    paths = GamePaths(profile)
    assert paths.game_root == steam.sd / "steamapps/common/Baldurs Gate 3"
    assert paths.drive_c == steam.sd / f"steamapps/compatdata/{BG3}/pfx/drive_c"


def test_verify_reports_missing_pieces(steam):
    paths = GamePaths(SKYRIM_PROFILE)
    warnings = paths.verify()
    assert warnings == ["SKSE loader not found: " + str(paths.se_loader)]

    import shutil
    shutil.rmtree(steam.root / f"steamapps/compatdata/{SKYRIM}")
    shutil.rmtree(paths.game_root)
    warnings = paths.verify()
    assert any(w.startswith("Game not found") for w in warnings)
    assert any(w.startswith("Data dir missing") for w in warnings)
    assert any("Proton prefix missing" in w for w in warnings)


def test_path_overrides_win(steam, tmp_path):
    custom = tmp_path / "games/Skyrim"
    config.save_path_overrides(str(SKYRIM), {
        "game_root": str(custom), "proton_prefix": str(tmp_path / "pfx"),
        "se_plugins_dir": str(tmp_path / "skse"),
    })
    paths = GamePaths(SKYRIM_PROFILE)
    assert paths.game_root == custom
    assert paths.data_dir == custom / "Data"
    assert paths.drive_c == tmp_path / "pfx/drive_c"
    assert paths.se_plugins_dir == tmp_path / "skse"
    config.save_path_overrides(str(SKYRIM), {})
    assert config.get_path_overrides(str(SKYRIM)) == {}


def test_engines_resolve_game_root_from_fake_steam(steam):
    from lsmm.engines.bepinex import BepInExEngine
    (steam.root / "steamapps/appmanifest_892970.acf").write_text("")
    engine = BepInExEngine({"steam_app_id": 892970, "install_subdir": "Valheim", "slug": "valheim"})
    assert engine.game_root == steam.root / "steamapps/common/Valheim"
    assert engine.plugins_dir == engine.game_root / "BepInEx/plugins"


# ── Launch options in localconfig.vdf ────────────────────────────────────────

def _localconfig(steam) -> str:
    return (steam.root / "userdata/12345/config/localconfig.vdf").read_text()


def test_launch_option_inserted_for_app_without_one(steam):
    assert config.set_steam_launch_option(steam.root, SKYRIM, '"/x/run_bepinex.sh" %command%') is True
    text = _localconfig(steam)
    block = text[text.index(f'"{SKYRIM}"'):text.index(f'"{BG3}"')]
    # KeyValues needs embedded quotes escaped, otherwise Steam misreads the file
    assert '"LaunchOptions"\t\t"\\"/x/run_bepinex.sh\\" %command%"' in block
    assert '"LastPlayed"' in block


def test_launch_option_replaced_not_duplicated(steam):
    config.set_steam_launch_option(steam.root, BG3, 'WINEDLLOVERRIDES="winhttp=n,b" %command%')
    text = _localconfig(steam)
    assert text.count('"LaunchOptions"') == 1
    assert "old %command%" not in text
    assert 'WINEDLLOVERRIDES=\\"winhttp=n,b\\" %command%' in text


def test_launch_option_unknown_app_or_no_userdata(steam, tmp_path):
    before = _localconfig(steam)
    assert config.set_steam_launch_option(steam.root, 424242, "x") is False
    assert _localconfig(steam) == before
    assert config.set_steam_launch_option(tmp_path / "empty", SKYRIM, "x") is False
