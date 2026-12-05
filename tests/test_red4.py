"""Cyberpunk 2077 / RED4 engine behavior (issue #39)."""

import io
import json
import subprocess
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from lsmm.core import installer
from lsmm.core.installer import ConflictError
from lsmm.core.config import load_profile
from lsmm.engines.red4 import RED4Engine, merge_wine_dll_overrides


@pytest.fixture()
def engine(tmp_path, monkeypatch):
    monkeypatch.setattr("lsmm.engines.red4.find_library_for_app", lambda _: tmp_path)
    monkeypatch.setattr("lsmm.core.staging.STAGING_ROOT", tmp_path / "staging")
    monkeypatch.setattr(installer, "MANIFEST_PATH", tmp_path / "manifest.json")
    monkeypatch.setattr(installer, "ARCHIVES_DIR", tmp_path / "archives")
    monkeypatch.setattr(installer, "BACKUPS_DIR", tmp_path / "backups")
    profile = {
        "slug": "cyberpunk_2077",
        "name": "Cyberpunk 2077",
        "steam_app_id": "1091500",
        "install_subdir": "Cyberpunk 2077",
        "game_exe": "bin/x64/Cyberpunk2077.exe",
        "engine": "red4",
        "red4ext": {"github_repo": "WopsS/RED4ext"},
        "redmod": {"executable": "tools/redmod/bin/redMod.exe"},
    }
    return RED4Engine(profile)


def make_zip(path: Path, files: dict[str, str]) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        for name, value in files.items():
            archive.writestr(name, value)
    return path


def test_cyberpunk_profile_facts_and_registration(monkeypatch, tmp_path):
    profile = load_profile("cyberpunk_2077")
    assert profile["steam_app_id"] == "1091500"
    assert profile["install_subdir"] == "Cyberpunk 2077"
    assert profile["game_exe"] == "bin/x64/Cyberpunk2077.exe"
    assert profile["nexus_domain"] == "cyberpunk2077"
    assert profile["engine"] == "red4"

    monkeypatch.setattr("lsmm.engines.red4.find_library_for_app", lambda _: tmp_path)
    from lsmm.engines import load_engine
    from lsmm.core import utils
    assert isinstance(load_engine(profile), RED4Engine)
    monkeypatch.setattr(utils, "load_profile", lambda _: dict(profile))
    assert isinstance(utils.load_engine("cyberpunk_2077"), RED4Engine)


@pytest.mark.parametrize(
    ("source", "destination"),
    [
        ("cool.archive", "archive/pc/mod/cool.archive"),
        ("cool.archive.xl", "archive/pc/mod/cool.archive.xl"),
        ("tweak.xl", "archive/pc/mod/tweak.xl"),
        ("script.reds", "r6/scripts/script.reds"),
        ("init.lua", "bin/x64/plugins/cyber_engine_tweaks/mods/FlatMod/init.lua"),
    ],
)
def test_flat_file_routing(engine, tmp_path, source, destination):
    archive = make_zip(tmp_path / f"{source}.zip", {source: "data"})
    engine.install(archive, mod_name="FlatMod", staging=True)
    deployed = engine.game_root / destination
    assert deployed.is_symlink()
    assert deployed.read_text() == "data"


def test_canonical_game_root_tree_is_preserved_in_staging(engine, tmp_path):
    archive = make_zip(tmp_path / "structured.zip", {
        "Wrapper/archive/pc/mod/a.archive": "a",
        "Wrapper/red4ext/plugins/P/plugin.dll": "dll",
        "Wrapper/bin/x64/plugins/cyber_engine_tweaks/mods/C/init.lua": "lua",
        "Wrapper/r6/scripts/test.reds": "reds",
    })
    engine.install(archive, mod_name="Structured", staging=True)
    for rel in (
        "archive/pc/mod/a.archive",
        "red4ext/plugins/P/plugin.dll",
        "bin/x64/plugins/cyber_engine_tweaks/mods/C/init.lua",
        "r6/scripts/test.reds",
    ):
        assert (engine.game_root / rel).is_symlink()


def test_flat_cet_package_routes_companion_files_with_init_lua(engine, tmp_path):
    archive = make_zip(tmp_path / "flat-cet.zip", {
        "init.lua": "lua",
        "config.json": "{}",
        "assets/icon.svg": "icon",
        "archive/pc/mod/also.archive": "archive",
    })
    engine.install(archive, mod_name="FlatCET", staging=True)
    cet_root = engine.game_root / "bin/x64/plugins/cyber_engine_tweaks/mods/FlatCET"
    assert (cet_root / "init.lua").read_text() == "lua"
    assert (cet_root / "config.json").read_text() == "{}"
    assert (cet_root / "assets/icon.svg").read_text() == "icon"
    assert (engine.game_root / "archive/pc/mod/also.archive").read_text() == "archive"
    assert not (engine.game_root / "config.json").exists()


def test_install_signature_accepts_gui_kwargs(engine, tmp_path):
    archive = make_zip(tmp_path / "gui.zip", {"x.archive": "x"})
    engine.install(
        archive, mod_name="Gui", force=True, nexus_meta={"mod_id": 1},
        fomod_files=None, staging=True,
    )
    assert (engine.game_root / "archive/pc/mod/x.archive").exists()


def test_staged_enable_disable_uninstall_lifecycle(engine, tmp_path):
    archive = make_zip(tmp_path / "life.zip", {"life.archive": "x"})
    engine.install(archive, mod_name="Life", staging=True)
    deployed = engine.game_root / "archive/pc/mod/life.archive"
    assert deployed.is_symlink()
    assert engine.list_mods()[0]["active"] is True

    engine.disable_mod("Life")
    assert not deployed.exists()
    assert engine.list_mods()[0]["active"] is False

    engine.enable_mod("Life")
    assert deployed.is_symlink()
    engine.uninstall("Life")
    assert not deployed.exists()
    assert not (tmp_path / "staging/cyberpunk_2077/Life").exists()
    assert engine.list_mods() == []


def test_merge_wine_overrides_preserves_existing_options():
    existing = 'MANGOHUD=1 WINEDLLOVERRIDES="dinput8=n,b" gamemoderun %command% --launcher-skip'
    merged = merge_wine_dll_overrides(existing, ("version", "winmm"))
    assert "MANGOHUD=1" in merged
    assert "gamemoderun %command% --launcher-skip" in merged
    assert 'WINEDLLOVERRIDES="dinput8=n,b;version=n,b;winmm=n,b"' in merged
    assert merge_wine_dll_overrides(merged, ("version", "winmm")) == merged


def test_setup_launch_updates_steam_options_without_discarding_existing(engine, tmp_path):
    engine.game_root.mkdir(parents=True)
    (engine.game_root / "red4ext").mkdir()
    (engine.game_root / "red4ext/red4ext.dll").write_bytes(b"core")
    (engine.game_root / "bin/x64").mkdir(parents=True)
    (engine.game_root / "bin/x64/version.dll").write_bytes(b"proxy")
    localconfig = tmp_path / "userdata/7/config/localconfig.vdf"
    localconfig.parent.mkdir(parents=True)
    localconfig.write_text('"1091500"\n{\n\t"LaunchOptions"\t\t"MANGOHUD=1 %command% --foo"\n}\n')
    with patch("lsmm.engines.red4.get_steam_root", return_value=tmp_path):
        option = engine.setup_launch()
    assert "MANGOHUD=1" in option and "--foo" in option
    assert "version=n,b;winmm=n,b" in localconfig.read_text()


def test_setup_launch_merges_each_steam_users_options_independently(engine, tmp_path):
    (engine.game_root / "red4ext").mkdir(parents=True)
    (engine.game_root / "red4ext/red4ext.dll").write_bytes(b"core")
    (engine.game_root / "bin/x64").mkdir(parents=True)
    (engine.game_root / "bin/x64/winmm.dll").write_bytes(b"proxy")
    configs = []
    for user, option in (("7", "MANGOHUD=1 %command%"), ("8", "gamescope %command% --foo")):
        localconfig = tmp_path / f"userdata/{user}/config/localconfig.vdf"
        localconfig.parent.mkdir(parents=True)
        localconfig.write_text(
            f'"1091500"\n{{\n\t"LaunchOptions"\t\t"{option}"\n}}\n'
        )
        configs.append(localconfig)
    with patch("lsmm.engines.red4.get_steam_root", return_value=tmp_path):
        engine.setup_launch()
    assert "MANGOHUD=1" in configs[0].read_text()
    assert "gamescope" in configs[1].read_text()
    assert "--foo" in configs[1].read_text()
    assert all("version=n,b;winmm=n,b" in path.read_text() for path in configs)


def test_framework_detection_requires_core_and_proxy_artifacts(engine):
    (engine.game_root / "red4ext").mkdir(parents=True)
    assert engine.is_framework_installed() is False
    (engine.game_root / "red4ext/red4ext.dll").write_bytes(b"core")
    assert engine.is_framework_installed() is False
    (engine.game_root / "bin/x64").mkdir(parents=True)
    (engine.game_root / "bin/x64/version.dll").write_bytes(b"proxy")
    assert engine.is_framework_installed() is True


def test_framework_detection_accepts_upstream_dll_casing(engine):
    """RED4ext releases use red4ext/RED4ext.dll on case-sensitive filesystems."""
    (engine.game_root / "red4ext").mkdir(parents=True)
    (engine.game_root / "red4ext/RED4ext.dll").write_bytes(b"core")
    (engine.game_root / "bin/x64").mkdir(parents=True)
    (engine.game_root / "bin/x64/winmm.dll").write_bytes(b"proxy")

    assert engine.is_framework_installed() is True


def test_red4ext_setup_uses_safe_extraction_and_configures_overrides(engine, tmp_path):
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, "w") as archive:
        archive.writestr("red4ext/bin/x64/version.dll", "dll")
        archive.writestr("red4ext/red4ext/red4ext.dll", "core")
        archive.writestr("red4ext/red4ext/config.ini", "cfg")
    release = json.dumps({
        "tag_name": "v1.2.3",
        "assets": [{"name": "red4ext_v1.2.3.zip", "browser_download_url": "https://download"}],
    }).encode()

    responses = []
    for body in (release, payload.getvalue()):
        response = MagicMock()
        response.read.side_effect = [body, b""] if body != release else None
        response.read.return_value = body
        response.headers = {"Content-Length": str(len(body))}
        response.__enter__.return_value = response
        responses.append(response)
    with patch("lsmm.engines.red4.urllib.request.urlopen", side_effect=responses), \
         patch.object(engine, "setup_launch", return_value="merged") as setup_launch:
        assert engine.setup_framework() == "v1.2.3"
    assert (engine.game_root / "bin/x64/version.dll").exists()
    assert (engine.game_root / "red4ext/config.ini").exists()
    setup_launch.assert_called_once_with()


def test_red4ext_setup_rolls_back_files_and_manifest_when_launch_setup_fails(engine):
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, "w") as archive:
        archive.writestr("red4ext/bin/x64/version.dll", "proxy")
        archive.writestr("red4ext/red4ext/red4ext.dll", "core")
    release = json.dumps({
        "tag_name": "v1",
        "assets": [{"name": "red4ext.zip", "browser_download_url": "https://download"}],
    }).encode()
    response1 = MagicMock(read=MagicMock(return_value=release))
    response1.__enter__.return_value = response1
    response2 = MagicMock(headers={"Content-Length": str(len(payload.getvalue()))})
    response2.read.side_effect = [payload.getvalue(), b""]
    response2.__enter__.return_value = response2
    with patch("lsmm.engines.red4.urllib.request.urlopen", side_effect=[response1, response2]), \
         patch.object(engine, "setup_launch", side_effect=RuntimeError("Steam write failed")):
        with pytest.raises(RuntimeError, match="Steam write failed"):
            engine.setup_framework()
    assert not (engine.game_root / "bin/x64/version.dll").exists()
    assert not (engine.game_root / "red4ext/red4ext.dll").exists()
    assert "RED4ext" not in installer.load_manifest()


def test_red4ext_setup_rejects_path_traversal(engine):
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, "w") as archive:
        archive.writestr("../escape.dll", "bad")
    release = json.dumps({
        "tag_name": "v1",
        "assets": [{"name": "red4ext.zip", "browser_download_url": "https://download"}],
    }).encode()
    response1 = MagicMock(read=MagicMock(return_value=release))
    response1.__enter__.return_value = response1
    response2 = MagicMock(headers={"Content-Length": str(len(payload.getvalue()))})
    response2.read.side_effect = [payload.getvalue(), b""]
    response2.__enter__.return_value = response2
    with patch("lsmm.engines.red4.urllib.request.urlopen", side_effect=[response1, response2]):
        with pytest.raises(RuntimeError, match="unsafe|traversal"):
            engine.setup_framework()
    assert not (engine.game_root.parent / "escape.dll").exists()


def test_redmod_install_and_activation_compile_deployed_state(engine, tmp_path):
    archive = make_zip(tmp_path / "redmod.zip", {
        "info.json": "{}",
        "archives/content.archive": "data",
    })
    with patch.object(engine, "compile_redmods") as compile_redmods:
        engine.install(archive, mod_name="RedMod", staging=True)
        assert (engine.game_root / "mods/RedMod/info.json").is_symlink()
        engine.disable_mod("RedMod")
        assert not (engine.game_root / "mods/RedMod/info.json").exists()
        engine.enable_mod("RedMod")
    assert compile_redmods.call_count == 3


def test_structured_redmod_tree_triggers_compilation(engine, tmp_path):
    archive = make_zip(tmp_path / "structured-redmod.zip", {
        "mods/AlreadyNamed/info.json": "{}",
        "mods/AlreadyNamed/archives/content.archive": "data",
    })
    with patch.object(engine, "compile_redmods") as compile_redmods:
        engine.install(archive, mod_name="Package", staging=True)
    compile_redmods.assert_called_once_with()
    assert (engine.game_root / "mods/AlreadyNamed/info.json").exists()


@pytest.mark.parametrize("operation", ["install", "enable", "disable", "uninstall"])
def test_redmod_compile_failure_rolls_back_operation(engine, tmp_path, operation):
    archive = make_zip(tmp_path / "redmod-transaction.zip", {
        "info.json": "{}",
        "archives/content.archive": "old",
    })
    with patch.object(engine, "compile_redmods"):
        engine.install(archive, mod_name="Transactional", staging=True)
    deployed = engine.game_root / "mods/Transactional/archives/content.archive"

    if operation == "install":
        with patch.object(engine, "compile_redmods"):
            engine.uninstall("Transactional")
        before_active = False
    elif operation == "enable":
        with patch.object(engine, "compile_redmods"):
            engine.disable_mod("Transactional")
        before_active = False
    else:
        before_active = True

    method_name = (
        f"{operation}_mod" if operation not in ("install", "uninstall") else operation
    )
    with patch.object(
        engine, "compile_redmods", side_effect=RuntimeError("compile failed")
    ):
        with pytest.raises(RuntimeError, match="compile failed"):
            if operation == "install":
                engine.install(archive, mod_name="Transactional", staging=True)
            else:
                getattr(engine, method_name)("Transactional")

    assert deployed.exists() is before_active
    assert ("Transactional" in installer.load_manifest()) is (operation != "install")
    staging_dir = tmp_path / "staging/cyberpunk_2077/Transactional"
    assert staging_dir.exists() is (operation != "install")


def test_failed_redmod_reinstall_restores_previous_version(engine, tmp_path):
    old_archive = make_zip(tmp_path / "old.zip", {
        "info.json": "{}", "archives/content.archive": "old",
    })
    new_archive = make_zip(tmp_path / "new.zip", {
        "info.json": "{}", "archives/content.archive": "new",
    })
    with patch.object(engine, "compile_redmods"):
        engine.install(old_archive, mod_name="ReplaceMe", staging=True)
    old_manifest = installer.load_manifest()["ReplaceMe"]
    deployed = engine.game_root / "mods/ReplaceMe/archives/content.archive"
    with patch.object(
        engine, "compile_redmods", side_effect=RuntimeError("bad replacement")
    ):
        with pytest.raises(RuntimeError, match="bad replacement"):
            engine.install(new_archive, mod_name="ReplaceMe", staging=True)
    staged = tmp_path / (
        "staging/cyberpunk_2077/ReplaceMe/mods/ReplaceMe/archives/content.archive"
    )
    assert deployed.read_text() == "old"
    assert staged.read_text() == "old"
    assert installer.load_manifest()["ReplaceMe"] == old_manifest


def test_uninstall_red4ext_removes_empty_framework_tree(engine):
    config = engine.game_root / "red4ext/config.ini"
    dll = engine.game_root / "bin/x64/version.dll"
    config.parent.mkdir(parents=True)
    dll.parent.mkdir(parents=True)
    config.write_text("cfg")
    dll.write_bytes(b"dll")
    installer.record_install(
        "RED4ext", engine.game_root / "download.zip", [config, dll],
        game_slug="cyberpunk_2077",
    )
    engine.uninstall("RED4ext")
    assert not (engine.game_root / "red4ext").exists()
    assert not config.exists() and not dll.exists()


def test_compile_redmods_invokes_redmod_through_protontricks(engine):
    exe = engine.game_root / "tools/redmod/bin/redMod.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"exe")
    with patch("lsmm.engines.red4.shutil.which", return_value="/usr/bin/protontricks-launch"), \
         patch("lsmm.engines.red4.subprocess.run") as run:
        run.return_value = subprocess.CompletedProcess([], 0, stdout="ok", stderr="")
        engine.compile_redmods()
    cmd = run.call_args.args[0]
    assert cmd[:3] == ["/usr/bin/protontricks-launch", "--appid", "1091500"]
    assert str(exe) in cmd
    assert "deploy" in cmd
    assert f"-root={engine.game_root}" in cmd


def test_compile_redmods_reports_missing_tool_and_command_failure(engine):
    exe = engine.game_root / "tools/redmod/bin/redMod.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"exe")
    with patch("lsmm.engines.red4.shutil.which", return_value=None):
        with pytest.raises(RuntimeError, match="protontricks-launch"):
            engine.compile_redmods()
    with patch("lsmm.engines.red4.shutil.which", return_value="protontricks-launch"), \
         patch("lsmm.engines.red4.subprocess.run", side_effect=subprocess.CalledProcessError(
             2, [], stderr="deploy exploded"
         )):
        with pytest.raises(RuntimeError, match="deploy exploded"):
            engine.compile_redmods()


@pytest.mark.parametrize("name", ["", ".", "..", "RED4ext", "red4EXT", "/tmp/evil", "a/b", r"a\b"])
def test_install_rejects_unsafe_mod_names_and_never_escapes_staging(engine, tmp_path, name):
    archive = make_zip(tmp_path / "safe.zip", {"safe.archive": "data"})
    with pytest.raises(ValueError, match="mod name"):
        engine.install(archive, mod_name=name)
    assert not (tmp_path / "evil").exists()


def test_install_rejects_symlinked_destination_parent_that_escapes_game(engine, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    engine.game_root.mkdir(parents=True)
    (engine.game_root / "archive").symlink_to(outside, target_is_directory=True)
    archive = make_zip(tmp_path / "escape.zip", {"escape.archive": "bad"})
    with pytest.raises((ValueError, ConflictError), match="unsafe|symlink|outside"):
        engine.install(archive, mod_name="Escape")
    assert not (outside / "pc/mod/escape.archive").exists()


def test_install_rejects_unmanaged_destination_even_with_force(engine, tmp_path):
    destination = engine.game_root / "archive/pc/mod/existing.archive"
    destination.parent.mkdir(parents=True)
    destination.write_text("user data")
    archive = make_zip(tmp_path / "conflict.zip", {"existing.archive": "mod data"})
    with pytest.raises(ConflictError, match="unmanaged"):
        engine.install(archive, mod_name="Conflict", force=True)
    assert destination.read_text() == "user data"


def test_route_rejects_flattened_destination_collisions(engine, tmp_path):
    archive = make_zip(tmp_path / "collision.zip", {
        "one/same.archive": "one", "two/same.archive": "two",
    })
    with pytest.raises(ValueError, match="collision"):
        engine.install(archive, mod_name="Collision")


def test_active_state_requires_symlink_to_own_staging(engine, tmp_path):
    archive = make_zip(tmp_path / "owned.zip", {"owned.archive": "data"})
    engine.install(archive, mod_name="Owned")
    deployed = engine.game_root / "archive/pc/mod/owned.archive"
    deployed.unlink()
    foreign = tmp_path / "foreign"
    foreign.write_text("foreign")
    deployed.symlink_to(foreign)
    assert engine.list_mods()[0]["active"] is False


def test_enable_rejects_destination_owned_by_another_active_mod(engine, tmp_path):
    first = make_zip(tmp_path / "first.zip", {"shared.archive": "first"})
    second = make_zip(tmp_path / "second.zip", {"shared.archive": "second"})
    engine.install(first, mod_name="First")
    engine.disable_mod("First")
    engine.install(second, mod_name="Second")
    with pytest.raises(ConflictError, match="Second"):
        engine.enable_mod("First")
    assert (engine.game_root / "archive/pc/mod/shared.archive").read_text() == "second"


def _framework_responses(payload: bytes, *, content_length=None):
    release = json.dumps({
        "tag_name": "v1",
        "assets": [{"name": "red4ext.zip", "browser_download_url": "https://download"}],
    }).encode()
    response1 = MagicMock(read=MagicMock(return_value=release))
    response1.__enter__.return_value = response1
    headers = {} if content_length is None else {"Content-Length": str(content_length)}
    response2 = MagicMock(headers=headers)
    response2.read.side_effect = [payload, b""]
    response2.__enter__.return_value = response2
    return [response1, response2]


def _install_framework_release(engine, files, *, version="v1", launch_error=None):
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, "w") as archive:
        for name, value in files.items():
            archive.writestr(f"red4ext/{name}", value)
    release = json.dumps({
        "tag_name": version,
        "assets": [{"name": "red4ext.zip", "browser_download_url": "https://download"}],
    }).encode()
    metadata = MagicMock(read=MagicMock(return_value=release))
    metadata.__enter__.return_value = metadata
    download = MagicMock(headers={"Content-Length": str(len(payload.getvalue()))})
    download.read.side_effect = [payload.getvalue(), b""]
    download.__enter__.return_value = download
    launch_result = RuntimeError(launch_error) if launch_error else "ok"
    with patch(
        "lsmm.engines.red4.urllib.request.urlopen", side_effect=[metadata, download]
    ), patch.object(engine, "setup_launch", side_effect=[launch_result]):
        return engine.setup_framework()


def _framework_files(version, **extra):
    return {
        "bin/x64/version.dll": f"proxy-{version}",
        "red4ext/red4ext.dll": f"core-{version}",
        **extra,
    }


def test_red4ext_upgrade_does_not_backup_v1_owned_files_as_user_data(engine):
    owned = engine.game_root / "red4ext/owned.dll"
    _install_framework_release(
        engine, _framework_files("v1", **{"red4ext/owned.dll": "owned-v1"})
    )
    _install_framework_release(
        engine, _framework_files("v2", **{"red4ext/owned.dll": "owned-v2"}), version="v2"
    )
    assert owned.read_text() == "owned-v2"

    engine.uninstall("RED4ext")

    assert not owned.exists()


def test_red4ext_upgrade_preserves_first_pre_framework_backup(engine):
    proxy = engine.game_root / "bin/x64/version.dll"
    proxy.parent.mkdir(parents=True)
    proxy.write_text("user-original")
    _install_framework_release(engine, _framework_files("v1"))
    first_entry = installer.load_manifest()["RED4ext"]
    first_backup = first_entry["backups"][str(proxy.resolve())]

    _install_framework_release(engine, _framework_files("v2"), version="v2")

    assert installer.load_manifest()["RED4ext"]["backups"][str(proxy.resolve())] == first_backup
    engine.uninstall("RED4ext")
    assert proxy.read_text() == "user-original"


@pytest.mark.parametrize("original", [None, "user-original"])
def test_red4ext_upgrade_reconciles_v1_file_omitted_from_v2(engine, original):
    removed = engine.game_root / "red4ext/removed.dll"
    if original is not None:
        removed.parent.mkdir(parents=True)
        removed.write_text(original)
    _install_framework_release(
        engine, _framework_files("v1", **{"red4ext/removed.dll": "removed-v1"})
    )

    _install_framework_release(engine, _framework_files("v2"), version="v2")

    entry = installer.load_manifest()["RED4ext"]
    assert removed.exists() is (original is not None)
    if original is not None:
        assert removed.read_text() == original
    assert str(removed.resolve()) not in entry["files"]
    assert str(removed.resolve()) not in entry["backups"]
    engine.uninstall("RED4ext")
    assert removed.exists() is (original is not None)
    if original is not None:
        assert removed.read_text() == original


def test_red4ext_upgrade_tracks_new_v2_file_for_uninstall(engine):
    added = engine.game_root / "red4ext/added.dll"
    _install_framework_release(engine, _framework_files("v1"))
    _install_framework_release(
        engine, _framework_files("v2", **{"red4ext/added.dll": "added-v2"}), version="v2"
    )
    assert added.read_text() == "added-v2"

    engine.uninstall("RED4ext")

    assert not added.exists()


def test_failed_red4ext_upgrade_restores_complete_v1_state(engine):
    retained = engine.game_root / "red4ext/retained.dll"
    omitted = engine.game_root / "red4ext/omitted.dll"
    added = engine.game_root / "red4ext/added.dll"
    _install_framework_release(engine, _framework_files(
        "v1",
        **{
            "red4ext/retained.dll": "retained-v1",
            "red4ext/omitted.dll": "omitted-v1",
        },
    ))
    old_manifest = installer.load_manifest()

    with pytest.raises(RuntimeError, match="launch failed"):
        _install_framework_release(
            engine,
            _framework_files(
                "v2",
                **{
                    "red4ext/retained.dll": "retained-v2",
                    "red4ext/added.dll": "added-v2",
                },
            ),
            version="v2",
            launch_error="launch failed",
        )

    assert retained.read_text() == "retained-v1"
    assert omitted.read_text() == "omitted-v1"
    assert not added.exists()
    assert installer.load_manifest() == old_manifest


@pytest.mark.parametrize("advertise_size", [True, False])
def test_red4ext_download_is_bounded_for_header_and_stream(engine, advertise_size):
    payload = b"x" * 32
    responses = _framework_responses(payload, content_length=len(payload) if advertise_size else None)
    with patch("lsmm.engines.red4.MAX_FRAMEWORK_DOWNLOAD", 16), \
         patch("lsmm.engines.red4.urllib.request.urlopen", side_effect=responses):
        with pytest.raises(RuntimeError, match="download.*limit|too large"):
            engine.setup_framework()


@pytest.mark.parametrize(
    ("files", "constant", "limit", "message"),
    [
        ({"a": "1", "b": "2"}, "MAX_FRAMEWORK_MEMBERS", 1, "members"),
        ({"large": "1234"}, "MAX_FRAMEWORK_MEMBER_SIZE", 3, "member"),
        ({"a": "12", "b": "34"}, "MAX_FRAMEWORK_TOTAL_SIZE", 3, "total"),
    ],
)
def test_red4ext_extraction_is_bounded(engine, files, constant, limit, message):
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, "w") as archive:
        for name, value in files.items():
            archive.writestr(name, value)
    responses = _framework_responses(payload.getvalue(), content_length=len(payload.getvalue()))
    with patch(f"lsmm.engines.red4.{constant}", limit), \
         patch("lsmm.engines.red4.urllib.request.urlopen", side_effect=responses):
        with pytest.raises(RuntimeError, match=message):
            engine.setup_framework()


def test_red4ext_setup_rejects_escaping_symlink_parent(engine, tmp_path):
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, "w") as archive:
        archive.writestr("red4ext/bin/x64/version.dll", "bad")
    outside = tmp_path / "outside-framework"
    outside.mkdir()
    engine.game_root.mkdir(parents=True)
    (engine.game_root / "bin").symlink_to(outside, target_is_directory=True)
    responses = _framework_responses(payload.getvalue(), content_length=len(payload.getvalue()))
    with patch("lsmm.engines.red4.urllib.request.urlopen", side_effect=responses):
        with pytest.raises(RuntimeError, match="unsafe|symlink|outside"):
            engine.setup_framework()
    assert not (outside / "x64/version.dll").exists()


def test_red4ext_uninstall_restores_preexisting_files_from_manifest(engine):
    existing = engine.game_root / "bin/x64/version.dll"
    existing.parent.mkdir(parents=True)
    existing.write_text("original")
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, "w") as archive:
        archive.writestr("red4ext/bin/x64/version.dll", "replacement")
        archive.writestr("red4ext/red4ext/red4ext.dll", "core")
    responses = _framework_responses(payload.getvalue(), content_length=len(payload.getvalue()))
    with patch("lsmm.engines.red4.urllib.request.urlopen", side_effect=responses), \
         patch.object(engine, "setup_launch", return_value="ok"):
        engine.setup_framework()
    entry = installer.load_manifest()["RED4ext"]
    assert str(existing.resolve()) in entry["backups"]
    assert existing.read_text() == "replacement"
    engine.uninstall("RED4ext")
    assert existing.read_text() == "original"
    assert not (engine.game_root / "red4ext/red4ext.dll").exists()


def test_redmod_failure_recompiles_restored_state(engine, tmp_path):
    archive = make_zip(tmp_path / "rollback-redmod.zip", {"info.json": "{}"})
    with patch.object(engine, "compile_redmods", side_effect=[RuntimeError("original"), None]) as compile_:
        with pytest.raises(RuntimeError, match="original"):
            engine.install(archive, mod_name="Rollback")
    assert compile_.call_count == 2


def test_redmod_failure_reports_rollback_recompile_failure(engine, tmp_path):
    archive = make_zip(tmp_path / "rollback-fail.zip", {"info.json": "{}"})
    with patch.object(
        engine, "compile_redmods",
        side_effect=[RuntimeError("original failure"), RuntimeError("rollback failure")],
    ):
        with pytest.raises(RuntimeError, match="original failure.*rollback failure"):
            engine.install(archive, mod_name="RollbackFailure")
