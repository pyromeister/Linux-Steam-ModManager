"""ModFolder engine tests (issue #90): SMAPI setup, install, uninstall, activation."""
import io
import json
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest

from lsmm.core import net, staging
from lsmm.core.installer import ConflictError, load_manifest, record_install
from lsmm.engines import modfolder
from lsmm.engines.modfolder import ModFolderEngine, _parse_smapi_manifest

SMAPI_CFG = {  # mirrors lsmm/games/stardew_valley.json, without the env prefix
    "github_repo": "Pathoschild/SMAPI",
    "asset_name": "installer.zip",
    "installer_subdir": "internal/linux",
    "install_dat": "install.dat",
    "executable": "StardewModdingAPI",
    "launch_script": "StardewModdingAPI",
    "game_deps_file": "Stardew Valley.deps.json",
}


class FakeResponse:
    def __init__(self, body: bytes):
        self._buf = io.BytesIO(body)
        self.headers = {"Content-Length": str(len(body))}

    def read(self, n=-1):
        return self._buf.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def zip_bytes(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


def make_zip(path: Path, files: dict[str, bytes]) -> Path:
    path.write_bytes(zip_bytes(files))
    return path


def smapi_manifest(uid: str, keys=None) -> bytes:
    return json.dumps({"Name": uid, "UniqueID": uid, "UpdateKeys": keys or []}).encode()


@pytest.fixture()
def make_engine(tmp_path, monkeypatch, lsmm_data):
    monkeypatch.setattr(modfolder, "find_library_for_app", lambda _: tmp_path / "steam")
    monkeypatch.setattr(modfolder, "get_path_overrides", lambda _: {})

    def _make(**extra) -> ModFolderEngine:
        profile = {"steam_app_id": "413150", "install_subdir": "Stardew Valley",
                   "slug": "stardew_valley", "smapi": SMAPI_CFG, **extra}
        return ModFolderEngine(profile)
    return _make


@pytest.fixture()
def engine(make_engine) -> ModFolderEngine:
    return make_engine()


# ── manifest.json parsing ────────────────────────────────────────────────────

def test_parse_smapi_manifest_tolerates_bom_comments_and_trailing_commas(tmp_path):
    p = tmp_path / "manifest.json"
    p.write_bytes(b'\xef\xbb\xbf{\n  // comment\n  "UniqueID": "a.b",\n  "UpdateKeys": ["Nexus:1",],\n}')
    assert _parse_smapi_manifest(p) == {"UniqueID": "a.b", "UpdateKeys": ["Nexus:1"]}


def test_parse_smapi_manifest_garbage_returns_none(tmp_path):
    p = tmp_path / "manifest.json"
    p.write_text("{not json")
    assert _parse_smapi_manifest(p) is None


# ── Paths, framework flags, launch ───────────────────────────────────────────

def test_mods_dir_from_profile(make_engine):
    eng = make_engine(modfolder={"mods_dir": "Content/Mods"})
    assert eng.mods_dir == eng.game_root / "Content/Mods"
    assert eng.paths is eng


def test_game_root_override(make_engine, monkeypatch, tmp_path):
    monkeypatch.setattr(modfolder, "get_path_overrides", lambda _: {"game_root": str(tmp_path / "custom")})
    eng = make_engine()
    assert eng.game_root == tmp_path / "custom"
    assert eng.mods_dir == tmp_path / "custom" / "Mods"


def test_framework_flags(make_engine):
    eng = make_engine()
    assert eng.has_framework_setup and eng.framework_name == "SMAPI"
    plain = make_engine(smapi=None)
    assert not plain.has_framework_setup
    assert plain.framework_config == {}


def test_setup_launch(engine):
    with pytest.raises(RuntimeError, match="not installed"):
        engine.setup_launch()
    engine.game_root.mkdir(parents=True)
    exe = engine.game_root / "StardewModdingAPI"
    exe.write_text("#!/bin/sh")
    exe.chmod(0o644)
    assert engine.setup_launch() == f'"{exe}" %command%'
    assert exe.stat().st_mode & 0o111


def test_setup_launch_env_prefix(make_engine):
    eng = make_engine(smapi={**SMAPI_CFG, "launch_env_prefix": "SMAPI_MODS_PATH=Mods"})
    eng.game_root.mkdir(parents=True)
    (eng.game_root / "StardewModdingAPI").write_text("")
    assert eng.setup_launch().startswith('SMAPI_MODS_PATH=Mods "')


def test_verify(engine):
    assert any("Game not found" in w for w in engine.verify())
    engine.game_root.mkdir(parents=True)
    assert any("Mods directory not found" in w for w in engine.verify())
    engine.mods_dir.mkdir()
    assert engine.verify() == []


# ── SMAPI setup (network mocked) ─────────────────────────────────────────────

def test_setup_framework_installs_smapi_from_nested_installer(engine):
    release = {"tag_name": "4.1.10", "assets": [
        {"name": "SMAPI-4.1.10-installer-for-developers.zip", "browser_download_url": "https://x/dev.zip"},
        {"name": "SMAPI-4.1.10-installer.zip", "browser_download_url": "https://x/installer.zip"},
    ]}
    engine.game_root.mkdir(parents=True)
    (engine.game_root / "Stardew Valley.deps.json").write_text("{}")
    inner = zip_bytes({"StardewModdingAPI": b"#!/bin/sh", "smapi-internal/core.dll": b"dll"})
    outer = zip_bytes({"SMAPI 4.1.10 installer/internal/linux/install.dat": inner})
    with patch.object(net, "request", return_value=json.dumps(release).encode()), \
         patch.object(net, "urlopen", return_value=FakeResponse(outer)) as urlopen:
        assert engine.setup_framework() == "4.1.10"
    assert urlopen.call_args.args[0].full_url == "https://x/installer.zip"
    exe = engine.game_root / "StardewModdingAPI"
    assert exe.exists() and exe.stat().st_mode & 0o111
    assert engine.is_framework_installed()
    assert (engine.game_root / "StardewModdingAPI.deps.json").exists()
    assert load_manifest("stardew_valley")["SMAPI"]["nexus"]["version"] == "4.1.10"
    assert {m["name"]: m["kind"] for m in engine.list_mods()}["SMAPI"] == "framework"


def test_setup_framework_without_asset(engine):
    release = {"tag_name": "4.1.10", "assets": [{"name": "other.zip", "browser_download_url": "https://x"}]}
    with patch.object(net, "request", return_value=json.dumps(release).encode()):
        with pytest.raises(RuntimeError, match="No SMAPI installer asset"):
            engine.setup_framework()


# ── Install ──────────────────────────────────────────────────────────────────

def test_install_wrapped_folder_uses_folder_name(engine, tmp_path):
    files = {"ContentPatcher/manifest.json": smapi_manifest("Path.CP"), "ContentPatcher/CP.dll": b"dll"}
    archive = make_zip(tmp_path / "download-123.zip", files)
    engine.install(archive)
    link = engine.mods_dir / "ContentPatcher"
    assert link.is_symlink() and (link / "CP.dll").exists()
    assert "ContentPatcher" in load_manifest("stardew_valley")
    assert staging.is_staged("stardew_valley", "ContentPatcher")


def test_install_flat_archive_uses_given_name(engine, tmp_path):
    archive = make_zip(tmp_path / "x.zip", {"manifest.json": smapi_manifest("a.b"), "A.dll": b"dll"})
    engine.install(archive, "FlatMod")
    assert (engine.mods_dir / "FlatMod" / "A.dll").exists()


def test_install_conflict_and_force(engine, tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "supports_staging", False)
    a = make_zip(tmp_path / "a.zip", {"Shared/config.json": b"a"})
    engine.install(a, "Shared")
    b = make_zip(tmp_path / "b.zip", {"Shared/config.json": b"b"})
    with pytest.raises(ConflictError):
        engine.install(b, "Other")
    engine.install(b, "Other", force=True)


def test_install_copy_mode_keeps_lowercase_dirs(engine, tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "supports_staging", False)
    archive = make_zip(tmp_path / "m.zip", {"M/assets/textures/a.png": b"png", "M/manifest.json": b"{}"})
    engine.install(archive)
    assert (engine.mods_dir / "M/assets/textures/a.png").exists()
    assert not (engine.mods_dir / "M").is_symlink()


# ── Uninstall ────────────────────────────────────────────────────────────────

def test_uninstall_staged_active_and_disabled(engine, tmp_path):
    engine.install(make_zip(tmp_path / "a.zip", {"A/manifest.json": b"{}"}))
    engine.disable_mod("A")
    engine.uninstall("A")
    assert list(engine.mods_dir.iterdir()) == []
    assert not staging.is_staged("stardew_valley", "A")
    assert "A" not in load_manifest("stardew_valley")


def test_uninstall_copy_mode_cleans_up(engine, tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "supports_staging", False)
    engine.install(make_zip(tmp_path / "a.zip", {"A/sub/file.txt": b"x", "A/manifest.json": b"{}"}))
    engine.uninstall("A")
    assert not (engine.mods_dir / "A").exists()
    assert "A" not in load_manifest("stardew_valley")


def test_uninstall_copy_mode_while_disabled(engine, tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "supports_staging", False)
    engine.install(make_zip(tmp_path / "a.zip", {"A/manifest.json": b"{}"}))
    engine.disable_mod("A")
    assert (engine.mods_dir / "A.disabled").exists()
    engine.uninstall("A")
    assert list(engine.mods_dir.iterdir()) == []
    assert "A" not in load_manifest("stardew_valley")


def test_uninstall_untracked(engine):
    (engine.mods_dir / "Loose").mkdir(parents=True)
    (engine.mods_dir / "Off.disabled").mkdir()
    engine.uninstall("Loose")
    engine.uninstall("Off")
    engine.uninstall("Ghost")
    assert list(engine.mods_dir.iterdir()) == []


# ── List / activation ────────────────────────────────────────────────────────

def test_list_untracked_skips_smapi_internal_and_reports_disabled(engine):
    (engine.mods_dir / "ConsoleCommands").mkdir(parents=True)
    (engine.mods_dir / "ConsoleCommands" / "manifest.json").write_bytes(smapi_manifest("SMAPI.ConsoleCommands"))
    (engine.mods_dir / "UserMod").mkdir()
    (engine.mods_dir / "OffMod.disabled").mkdir()
    (engine.mods_dir / "readme.txt").write_text("not a mod")
    mods = {m["name"]: m for m in engine.list_mods()}
    assert set(mods) == {"UserMod", "OffMod"}
    assert mods["UserMod"]["active"] is True and mods["UserMod"]["untracked"] is True
    assert mods["OffMod"]["active"] is False


def test_list_skips_other_games_and_stale_roots(engine, tmp_path):
    record_install("Other", tmp_path / "x.zip", [], game_slug="rimworld")
    record_install("Stale", tmp_path / "x.zip", [tmp_path / "elsewhere/file.txt"], game_slug="stardew_valley")
    assert engine.list_mods() == []


def test_staged_disable_enable(engine, tmp_path):
    engine.install(make_zip(tmp_path / "a.zip", {"A/manifest.json": b"{}"}))
    engine.disable_mod("A")
    assert {m["name"]: m for m in engine.list_mods()}["A"]["active"] is False
    engine.enable_mod("A")
    assert {m["name"]: m for m in engine.list_mods()}["A"]["active"] is True


def test_copy_mode_disable_enable_renames_folder(engine, tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "supports_staging", False)
    engine.install(make_zip(tmp_path / "a.zip", {"A/manifest.json": b"{}"}))
    engine.disable_mod("A")
    assert (engine.mods_dir / "A.disabled").is_dir()
    mods = {m["name"]: m for m in engine.list_mods()}
    assert mods["A"]["active"] is False and "untracked" not in mods["A"]
    engine.enable_mod("A")
    assert (engine.mods_dir / "A").is_dir()


def test_untracked_disable_enable(engine):
    (engine.mods_dir / "Loose").mkdir(parents=True)
    engine.disable_mod("Loose")
    assert (engine.mods_dir / "Loose.disabled").is_dir()
    engine.enable_mod("Loose")
    assert (engine.mods_dir / "Loose").is_dir()


def test_filesystem_nexus_ids(engine):
    assert engine.filesystem_nexus_ids() == set()
    for name, keys in {"A": ["Nexus:1915", "GitHub:x/y"], "B": ["nexus:7"], "C": []}.items():
        (engine.mods_dir / name).mkdir(parents=True)
        (engine.mods_dir / name / "manifest.json").write_bytes(smapi_manifest(name, keys))
    assert engine.filesystem_nexus_ids() == {1915, 7}
