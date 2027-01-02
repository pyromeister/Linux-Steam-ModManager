"""Cyberpunk 2077 / RED4 engine behavior (issue #39)."""

import io
import json
import os
import subprocess
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from lsmm.core import installer
from lsmm.core.installer import ArchiveVariantsError, ConflictError
from lsmm.core.config import load_profile
from lsmm.engines.red4 import RED4Engine, merge_wine_dll_overrides


def hard_linked(path: Path) -> bool:
    """A deploy_mod deployment: a regular file sharing its staged inode."""
    return path.is_file() and not path.is_symlink() and path.stat().st_nlink > 1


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
    assert hard_linked(deployed)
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
        assert hard_linked(engine.game_root / rel)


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
    assert hard_linked(deployed)
    assert engine.list_mods()[0]["active"] is True

    engine.disable_mod("Life")
    assert not deployed.exists()
    assert engine.list_mods()[0]["active"] is False

    engine.enable_mod("Life")
    assert hard_linked(deployed)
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
    with patch("lsmm.core.config.get_steam_root", return_value=tmp_path):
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
    with patch("lsmm.core.config.get_steam_root", return_value=tmp_path):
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
    with patch("lsmm.engines.red4.net.urlopen", side_effect=responses), \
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
    with patch("lsmm.engines.red4.net.urlopen", side_effect=[response1, response2]), \
         patch.object(engine, "setup_launch", side_effect=RuntimeError("Steam write failed")):
        with pytest.raises(RuntimeError, match="Steam write failed"):
            engine.setup_framework()
    assert not (engine.game_root / "bin/x64/version.dll").exists()
    assert not (engine.game_root / "red4ext/red4ext.dll").exists()
    assert "RED4ext" not in installer.load_manifest("cyberpunk_2077")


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
    with patch("lsmm.engines.red4.net.urlopen", side_effect=[response1, response2]):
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
        assert hard_linked(engine.game_root / "mods/RedMod/info.json")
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
    assert ("Transactional" in installer.load_manifest("cyberpunk_2077")) is (operation != "install")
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
    old_manifest = installer.load_manifest("cyberpunk_2077")["ReplaceMe"]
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
    assert installer.load_manifest("cyberpunk_2077")["ReplaceMe"] == old_manifest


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


def test_compile_redmods_has_timeout(engine):
    from lsmm.core import limits
    exe = engine.game_root / "tools/redmod/bin/redMod.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"exe")
    with patch("lsmm.engines.red4.shutil.which", return_value="protontricks-launch"), \
         patch("lsmm.engines.red4.subprocess.run",
               side_effect=subprocess.TimeoutExpired([], limits.REDMOD_TIMEOUT)) as run:
        with pytest.raises(RuntimeError, match="did not finish"):
            engine.compile_redmods()
    assert run.call_args.kwargs["timeout"] == limits.REDMOD_TIMEOUT


def test_setup_framework_refuses_http_download_url(engine, monkeypatch):
    """The release asset URL comes from the network: plain HTTP is refused (#84)."""
    from lsmm.core import net
    release = {"tag_name": "v1", "assets": [
        {"name": "red4ext_1.zip", "browser_download_url": "http://evil.example/red4ext.zip"}]}
    metadata = MagicMock()
    metadata.__enter__.return_value = metadata
    metadata.read.side_effect = [json.dumps(release).encode(), b""]
    metadata.headers = {}
    opened = []

    def fake_open(req, timeout=None):
        opened.append(req.full_url)
        return metadata

    monkeypatch.setattr(net._OPENER, "open", fake_open)
    with pytest.raises((net.InsecureURLError, RuntimeError), match="non-HTTPS"):
        engine.setup_framework()
    assert opened == ["https://api.github.com/repos/WopsS/RED4ext/releases/latest"]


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


def test_install_blocks_unmanaged_destination_without_force(engine, tmp_path):
    destination = engine.game_root / "archive/pc/mod/existing.archive"
    destination.parent.mkdir(parents=True)
    destination.write_text("user data")
    archive = make_zip(tmp_path / "conflict.zip", {"existing.archive": "mod data"})
    with pytest.raises(ConflictError, match="unmanaged"):
        engine.install(archive, mod_name="Conflict")
    assert destination.read_text() == "user data"
    assert not (tmp_path / "backups/cyberpunk_2077/Conflict").exists()


def test_force_install_backs_up_unmanaged_file_and_uninstall_restores_it(engine, tmp_path):
    destination = engine.game_root / "engine/tools/scc.exe"
    destination.parent.mkdir(parents=True)
    destination.write_text("manual redscript")
    archive = make_zip(tmp_path / "redscript.zip", {
        "engine/tools/scc.exe": "new redscript", "r6/config/cybercmd/scc.toml": "config",
    })

    engine.install(archive, mod_name="redscript", force=True)

    assert destination.read_text() == "new redscript"
    assert hard_linked(destination)
    backups = installer.load_manifest("cyberpunk_2077")["redscript"]["backups"]
    backup = Path(backups[str(destination.absolute())])
    assert backup.is_relative_to(tmp_path / "backups/cyberpunk_2077/redscript")
    assert backup.read_text() == "manual redscript"
    assert not list((tmp_path / "staging/cyberpunk_2077").glob(".redscript.unmanaged-*"))

    engine.uninstall("redscript")

    assert destination.read_text() == "manual redscript"
    assert not backup.exists()
    assert "redscript" not in installer.load_manifest("cyberpunk_2077")


def test_reinstall_after_unmanaged_takeover_keeps_original_backup(engine, tmp_path):
    destination = engine.game_root / "engine/tools/scc.exe"
    destination.parent.mkdir(parents=True)
    destination.write_text("manual redscript")
    first = make_zip(tmp_path / "redscript-1.zip", {
        "engine/tools/scc.exe": "v1", "r6/config/cybercmd/scc.toml": "config",
    })
    second = make_zip(tmp_path / "redscript-2.zip", {
        "engine/tools/scc.exe": "v2", "r6/config/cybercmd/scc.toml": "config",
    })
    engine.install(first, mod_name="redscript", force=True)

    engine.install(second, mod_name="redscript")

    assert destination.read_text() == "v2"
    engine.uninstall("redscript")
    assert destination.read_text() == "manual redscript"


def test_failed_force_install_restores_unmanaged_file_and_drops_backup(engine, tmp_path):
    destination = engine.game_root / "archive/pc/mod/existing.archive"
    destination.parent.mkdir(parents=True)
    destination.write_text("user data")
    archive = make_zip(tmp_path / "conflict.zip", {"existing.archive": "mod data"})
    manifest_before = installer.load_manifest("cyberpunk_2077")

    with patch("lsmm.engines.red4.deploy_mod", side_effect=RuntimeError("deploy failed")):
        with pytest.raises(RuntimeError, match="deploy failed"):
            engine.install(archive, mod_name="Conflict", force=True)

    assert destination.read_text() == "user data"
    assert not destination.is_symlink()
    assert installer.load_manifest("cyberpunk_2077") == manifest_before
    assert not (tmp_path / "staging/cyberpunk_2077/Conflict").exists()
    assert not list((tmp_path / "backups/cyberpunk_2077/Conflict").rglob("*.archive"))
    assert not list((tmp_path / "staging/cyberpunk_2077").glob(".Conflict.unmanaged-*"))


def test_install_blocks_managed_conflict_without_force(engine, tmp_path):
    first = make_zip(tmp_path / "managed-first.zip", {"shared.archive": "first"})
    second = make_zip(tmp_path / "managed-second.zip", {"shared.archive": "second"})
    engine.install(first, mod_name="First")

    with pytest.raises(ConflictError, match="First"):
        engine.install(second, mod_name="Second")

    destination = engine.game_root / "archive/pc/mod/shared.archive"
    assert destination.read_text() == "first"
    assert "Second" not in installer.load_manifest("cyberpunk_2077")


def test_force_install_replaces_managed_conflict(engine, tmp_path):
    first = make_zip(tmp_path / "force-first.zip", {"shared.archive": "first"})
    second = make_zip(tmp_path / "force-second.zip", {"shared.archive": "second"})
    engine.install(first, mod_name="First")

    engine.install(second, mod_name="Second", force=True)

    destination = engine.game_root / "archive/pc/mod/shared.archive"
    assert destination.read_text() == "second"
    assert os.path.samefile(
        destination, tmp_path / "staging/cyberpunk_2077/Second/archive/pc/mod/shared.archive"
    )


def test_old_staged_owner_uninstall_preserves_forced_winner(engine, tmp_path):
    first = make_zip(tmp_path / "owner-first.zip", {"shared.archive": "old"})
    second = make_zip(tmp_path / "owner-second.zip", {"shared.archive": "winner"})
    engine.install(first, mod_name="First")
    engine.install(second, mod_name="Second", force=True)

    engine.uninstall("First")

    destination = engine.game_root / "archive/pc/mod/shared.archive"
    assert destination.read_text() == "winner"
    assert hard_linked(destination)
    assert "Second" in installer.load_manifest("cyberpunk_2077")


def test_force_install_with_mixed_managed_and_unmanaged_conflicts(engine, tmp_path):
    first = make_zip(tmp_path / "mixed-first.zip", {"managed.archive": "old"})
    engine.install(first, mod_name="First")
    unmanaged = engine.game_root / "archive/pc/mod/unmanaged.archive"
    unmanaged.write_text("user")
    candidate = make_zip(tmp_path / "mixed-candidate.zip", {
        "managed.archive": "new", "unmanaged.archive": "replacement",
    })

    with pytest.raises(ConflictError, match="unmanaged"):
        engine.install(candidate, mod_name="Second")
    engine.install(candidate, mod_name="Second", force=True)

    assert (engine.game_root / "archive/pc/mod/managed.archive").read_text() == "new"
    assert unmanaged.read_text() == "replacement"
    engine.uninstall("Second")
    assert unmanaged.read_text() == "user"


def test_force_with_unmanaged_and_ambiguous_conflicts_is_atomic(engine, tmp_path):
    first = make_zip(tmp_path / "stale-owner.zip", {"shared.archive": "managed"})
    engine.install(first, mod_name="First")
    engine.disable_mod("First")
    stale = engine.game_root / "archive/pc/mod/shared.archive"
    stale.parent.mkdir(parents=True, exist_ok=True)
    stale.write_text("user replacement")
    unmanaged = engine.game_root / "archive/pc/mod/unmanaged.archive"
    unmanaged.write_text("user")
    candidate = make_zip(tmp_path / "mixed-candidate.zip", {
        "shared.archive": "new", "unmanaged.archive": "replacement",
    })
    manifest_before = installer.load_manifest("cyberpunk_2077")

    with pytest.raises(ConflictError, match="unmanaged"):
        engine.install(candidate, mod_name="Second", force=True)

    assert stale.read_text() == "user replacement"
    assert unmanaged.read_text() == "user"
    assert installer.load_manifest("cyberpunk_2077") == manifest_before
    assert not (tmp_path / "staging/cyberpunk_2077/Second").exists()
    assert not (tmp_path / "backups/cyberpunk_2077/Second").exists()


def test_copy_fallback_old_owner_uninstall_cannot_delete_identical_winner(
    engine, tmp_path,
):
    first = make_zip(tmp_path / "copy-first.zip", {"shared.archive": "same"})
    second = make_zip(tmp_path / "copy-second.zip", {"shared.archive": "same"})
    with patch("lsmm.core.staging.os.link", side_effect=OSError("no links")):
        engine.install(first, mod_name="First")
        engine.install(second, mod_name="Second", force=True)

    engine.uninstall("First")

    destination = engine.game_root / "archive/pc/mod/shared.archive"
    assert destination.read_text() == "same"
    assert "Second" in installer.load_manifest("cyberpunk_2077")


def test_disabled_copy_fallback_claim_blocks_then_force_transfers_ownership(
    engine, tmp_path,
):
    old = make_zip(tmp_path / "dormant-old.zip", {"shared.archive": "same"})
    winner = make_zip(tmp_path / "dormant-winner.zip", {"shared.archive": "same"})
    with patch("lsmm.core.staging.os.link", side_effect=OSError("no links")):
        engine.install(old, mod_name="Old")
    engine.disable_mod("Old")

    destination = engine.game_root / "archive/pc/mod/shared.archive"
    old_source = tmp_path / "staging/cyberpunk_2077/Old/archive/pc/mod/shared.archive"
    manifest_before = installer.load_manifest("cyberpunk_2077")
    assert not destination.exists()
    assert old_source.read_text() == "same"

    with pytest.raises(ConflictError, match="Old"):
        engine.install(winner, mod_name="Winner")

    assert not destination.exists()
    assert old_source.read_text() == "same"
    assert installer.load_manifest("cyberpunk_2077") == manifest_before

    with patch("lsmm.core.staging.os.link", side_effect=OSError("no links")):
        engine.install(winner, mod_name="Winner", force=True)

    assert destination.read_text() == "same"
    assert not old_source.exists()
    assert str(old_source.absolute()) not in installer.load_manifest("cyberpunk_2077")["Old"]["files"]
    engine.uninstall("Old")
    assert destination.read_text() == "same"
    assert "Winner" in installer.load_manifest("cyberpunk_2077")


def test_same_name_reinstall_rejects_foreign_claim_on_own_active_deployment(
    engine, tmp_path,
):
    original = make_zip(tmp_path / "same-owned.zip", {"shared.archive": "original"})
    replacement = make_zip(tmp_path / "same-new.zip", {"shared.archive": "replacement"})
    engine.install(original, mod_name="Same")
    destination = engine.game_root / "archive/pc/mod/shared.archive"
    manifest = installer.load_manifest("cyberpunk_2077")
    manifest["Foreign"] = {
        "archive": str(tmp_path / "foreign.zip"),
        "files": [str(destination.absolute())],
        "game": "cyberpunk_2077",
        "backups": {},
    }
    installer.save_manifest(manifest, "cyberpunk_2077")
    manifest_before = installer.load_manifest("cyberpunk_2077")

    with pytest.raises(ConflictError, match="Foreign|ambiguous"):
        engine.install(replacement, mod_name="Same", force=True)

    assert destination.read_text() == "original"
    assert os.path.samefile(
        destination, tmp_path / "staging/cyberpunk_2077/Same/archive/pc/mod/shared.archive"
    )
    assert installer.load_manifest("cyberpunk_2077") == manifest_before


def test_nonstaged_prior_owner_uninstall_cannot_remove_forced_winner(engine, tmp_path):
    destination = engine.game_root / "archive/pc/mod/shared.archive"
    destination.parent.mkdir(parents=True)
    destination.write_text("legacy")
    installer.record_install(
        "Legacy", tmp_path / "legacy.zip", [destination],
        game_slug="cyberpunk_2077",
    )
    winner = make_zip(tmp_path / "nonstaged-winner.zip", {"shared.archive": "winner"})

    engine.install(winner, mod_name="Winner", force=True)
    engine.uninstall("Legacy")

    assert destination.read_text() == "winner"
    assert hard_linked(destination)


def test_forced_backup_transfer_restores_original_when_winner_is_uninstalled(
    engine, tmp_path,
):
    destination = engine.game_root / "archive/pc/mod/shared.archive"
    destination.parent.mkdir(parents=True)
    destination.write_text("legacy replacement")
    backup = tmp_path / "backups/cyberpunk_2077/Legacy/shared.archive"
    backup.parent.mkdir(parents=True)
    backup.write_text("user original")
    installer.record_install(
        "Legacy", tmp_path / "legacy.zip", [destination],
        game_slug="cyberpunk_2077",
        backups={str(destination.resolve()): str(backup)},
    )
    winner = make_zip(tmp_path / "backup-winner.zip", {"shared.archive": "winner"})

    engine.install(winner, mod_name="Winner", force=True)
    assert str(destination.absolute()) in installer.load_manifest("cyberpunk_2077")["Winner"]["backups"]
    engine.uninstall("Legacy")
    assert destination.read_text() == "winner"
    engine.uninstall("Winner")

    assert destination.read_text() == "user original"
    assert not backup.exists()


def test_backup_transfers_from_staged_prior_owner_to_latest_winner(engine, tmp_path):
    destination = engine.game_root / "archive/pc/mod/shared.archive"
    destination.parent.mkdir(parents=True)
    destination.write_text("legacy replacement")
    backup = tmp_path / "backups/cyberpunk_2077/Legacy/shared.archive"
    backup.parent.mkdir(parents=True)
    backup.write_text("user original")
    installer.record_install(
        "Legacy", tmp_path / "legacy.zip", [destination],
        game_slug="cyberpunk_2077",
        backups={str(destination.resolve()): str(backup)},
    )
    first = make_zip(tmp_path / "backup-first.zip", {"shared.archive": "first"})
    winner = make_zip(tmp_path / "backup-latest.zip", {"shared.archive": "latest"})

    engine.install(first, mod_name="First", force=True)
    engine.install(winner, mod_name="Winner", force=True)
    engine.uninstall("First")
    engine.uninstall("Legacy")
    engine.uninstall("Winner")

    assert destination.read_text() == "user original"
    assert not backup.exists()


def test_force_install_post_deploy_failure_restores_old_symlink_source_and_manifest(
    engine, tmp_path,
):
    first = make_zip(tmp_path / "rollback-owner.zip", {"shared.archive": "old"})
    second = make_zip(tmp_path / "rollback-winner.zip", {"shared.archive": "new"})
    engine.install(first, mod_name="First")
    destination = engine.game_root / "archive/pc/mod/shared.archive"
    source = tmp_path / "staging/cyberpunk_2077/First/archive/pc/mod/shared.archive"
    manifest_before = installer.load_manifest("cyberpunk_2077")

    with patch("lsmm.engines.red4.record_install", side_effect=RuntimeError("manifest failed")):
        with pytest.raises(RuntimeError, match="manifest failed"):
            engine.install(second, mod_name="Second", force=True)

    assert source.read_text() == "old"
    assert hard_linked(destination)
    assert os.path.samefile(destination, source)
    assert destination.read_text() == "old"
    assert installer.load_manifest("cyberpunk_2077") == manifest_before


def test_route_reports_variant_folders_instead_of_guessing(engine, tmp_path):
    archive = make_zip(tmp_path / "collision.zip", {
        "one/same.archive": "one", "two/same.archive": "two",
    })
    with pytest.raises(ArchiveVariantsError) as info:
        engine.install(archive, mod_name="Collision")
    assert info.value.variants == ["one", "two"]
    assert info.value.collisions == ["archive/pc/mod/same.archive"]
    assert "Collision" not in installer.load_manifest("cyberpunk_2077")
    assert not (engine.game_root / "archive/pc/mod/same.archive").exists()


def test_redscript_variants_like_no_exit_crouch_install_the_chosen_one(engine, tmp_path):
    # Shape of the archive from the live report: one .reds per option folder.
    archive = make_zip(tmp_path / "NoExitCrouch.zip", {
        "Wrapper/Only Melee/NoExitCrouchWithStealthMeleeAttacks.reds": "melee",
        "Wrapper/Melee and Ranged/NoExitCrouchWithStealthMeleeAttacks.reds": "both",
    })
    with pytest.raises(ArchiveVariantsError) as info:
        engine.install(archive, mod_name="NoExitCrouch")
    assert info.value.variants == ["Melee and Ranged", "Only Melee"]
    assert isinstance(info.value, ValueError)  # old callers still see an error

    engine.install(archive, mod_name="NoExitCrouch", variant="Only Melee")
    deployed = engine.game_root / "r6/scripts/NoExitCrouchWithStealthMeleeAttacks.reds"
    assert deployed.read_text() == "melee"
    assert installer.load_manifest("cyberpunk_2077")["NoExitCrouch"]["variant"] == "Only Melee"


def test_variant_keeps_its_canonical_tree(engine, tmp_path):
    archive = make_zip(tmp_path / "options.zip", {
        "Option A/r6/scripts/mod.reds": "a",
        "Option A/archive/pc/mod/a.archive": "a",
        "Option B/r6/scripts/mod.reds": "b",
    })
    engine.install(archive, mod_name="Options", variant="Option A")
    assert (engine.game_root / "r6/scripts/mod.reds").read_text() == "a"
    assert (engine.game_root / "archive/pc/mod/a.archive").read_text() == "a"


@pytest.mark.parametrize("variant", ["missing", "..", "Option A/r6", ""])
def test_unknown_or_unsafe_variant_is_rejected(engine, tmp_path, variant):
    archive = make_zip(tmp_path / "options.zip", {
        "Option A/r6/scripts/mod.reds": "a", "Option B/r6/scripts/mod.reds": "b",
    })
    with pytest.raises(ValueError, match="Variant not found"):
        engine.install(archive, mod_name="Options", variant=variant)


def test_identical_duplicates_are_installed_once(engine, tmp_path):
    archive = make_zip(tmp_path / "dupes.zip", {
        "script.reds": "same", "loose copy/script.reds": "same",
    })
    engine.install(archive, mod_name="Dupes")
    assert (engine.game_root / "r6/scripts/script.reds").read_text() == "same"


def test_different_files_in_one_folder_are_not_offered_as_variants(engine, tmp_path):
    archive = make_zip(tmp_path / "mixed.zip", {
        "script.reds": "root", "sub/script.reds": "nested",
    })
    with pytest.raises(ArchiveVariantsError) as info:
        engine.install(archive, mod_name="Mixed")
    assert info.value.variants == []
    assert "r6/scripts/script.reds" in str(info.value)


def test_fomod_selection_limits_the_routed_files(engine, tmp_path):
    archive = make_zip(tmp_path / "fomod.zip", {
        "fomod/ModuleConfig.xml": "<config/>",
        "A/mod.reds": "a", "B/mod.reds": "b",
    })
    engine.install(archive, mod_name="Picked", fomod_files=[("B/mod.reds", "r6/scripts/mod.reds")])
    assert (engine.game_root / "r6/scripts/mod.reds").read_text() == "b"


def test_fomod_selection_blocks_path_traversal(engine, tmp_path):
    archive = make_zip(tmp_path / "evil.zip", {"A/mod.reds": "a"})
    with pytest.raises(ValueError, match="traversal"):
        engine.install(archive, mod_name="Evil", fomod_files=[("A/mod.reds", "../../escape.reds")])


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
    first_staging = tmp_path / "staging/cyberpunk_2077/First"
    parked_staging = tmp_path / "parked-first-staging"
    first_staging.rename(parked_staging)
    engine.install(second, mod_name="Second")
    parked_staging.rename(first_staging)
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
        "lsmm.engines.red4.net.urlopen", side_effect=[metadata, download]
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
    first_entry = installer.load_manifest("cyberpunk_2077")["RED4ext"]
    first_backup = first_entry["backups"][str(proxy.resolve())]

    _install_framework_release(engine, _framework_files("v2"), version="v2")

    assert installer.load_manifest("cyberpunk_2077")["RED4ext"]["backups"][str(proxy.resolve())] == first_backup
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

    entry = installer.load_manifest("cyberpunk_2077")["RED4ext"]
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
    old_manifest = installer.load_manifest("cyberpunk_2077")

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
    assert installer.load_manifest("cyberpunk_2077") == old_manifest


@pytest.mark.parametrize("advertise_size", [True, False])
def test_red4ext_download_is_bounded_for_header_and_stream(engine, advertise_size):
    payload = b"x" * 32
    responses = _framework_responses(payload, content_length=len(payload) if advertise_size else None)
    with patch("lsmm.engines.red4.MAX_FRAMEWORK_DOWNLOAD", 16), \
         patch("lsmm.engines.red4.net.urlopen", side_effect=responses):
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
         patch("lsmm.engines.red4.net.urlopen", side_effect=responses):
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
    with patch("lsmm.engines.red4.net.urlopen", side_effect=responses):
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
    with patch("lsmm.engines.red4.net.urlopen", side_effect=responses), \
         patch.object(engine, "setup_launch", return_value="ok"):
        engine.setup_framework()
    entry = installer.load_manifest("cyberpunk_2077")["RED4ext"]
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


def test_force_rejects_disabled_staged_owner_replaced_by_unmanaged_file(engine, tmp_path):
    first = make_zip(tmp_path / "stale-owner.zip", {"shared.archive": "managed"})
    winner = make_zip(tmp_path / "stale-winner.zip", {"shared.archive": "winner"})
    engine.install(first, mod_name="First")
    engine.disable_mod("First")
    destination = engine.game_root / "archive/pc/mod/shared.archive"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text("user replacement")

    with pytest.raises(ConflictError, match="unmanaged"):
        engine.install(winner, mod_name="Winner", force=True)

    assert destination.read_text() == "user replacement"
    assert "Winner" not in installer.load_manifest("cyberpunk_2077")


def test_same_mod_reinstall_restores_backup_for_dropped_path(engine, tmp_path):
    destination = engine.game_root / "archive/pc/mod/shared.archive"
    destination.parent.mkdir(parents=True)
    destination.write_text("managed predecessor")
    backup = tmp_path / "backups/cyberpunk_2077/Legacy/shared.archive"
    backup.parent.mkdir(parents=True)
    backup.write_text("user original")
    installer.record_install(
        "Legacy", tmp_path / "legacy.zip", [destination],
        game_slug="cyberpunk_2077",
        backups={str(destination.resolve()): str(backup)},
    )
    first = make_zip(tmp_path / "same-first.zip", {"shared.archive": "first"})
    replacement = make_zip(tmp_path / "same-replacement.zip", {"other.archive": "other"})
    engine.install(first, mod_name="Same", force=True)

    engine.install(replacement, mod_name="Same")

    entry = installer.load_manifest("cyberpunk_2077")["Same"]
    assert destination.read_text() == "user original"
    assert str(destination.absolute()) not in entry["backups"]
    destination.write_text("new user data")
    engine.uninstall("Same")
    assert destination.read_text() == "new user data"


def test_disabled_same_name_reinstall_partial_backup_restore_is_atomic(engine, tmp_path):
    destination = engine.game_root / "archive/pc/mod/shared.archive"
    destination.parent.mkdir(parents=True)
    destination.write_text("managed predecessor")
    backup = tmp_path / "backups/cyberpunk_2077/Legacy/shared.archive"
    backup.parent.mkdir(parents=True)
    backup.write_text("user original")
    installer.record_install(
        "Legacy", tmp_path / "legacy.zip", [destination],
        game_slug="cyberpunk_2077",
        backups={str(destination.resolve()): str(backup)},
    )
    original = make_zip(tmp_path / "partial-original.zip", {"shared.archive": "old mod"})
    replacement = make_zip(
        tmp_path / "partial-replacement.zip", {"replacement.archive": "new mod"}
    )
    engine.install(original, mod_name="Same", force=True)
    engine.uninstall("Legacy")
    engine.disable_mod("Same")
    staging_dir = tmp_path / "staging/cyberpunk_2077/Same"
    manifest_before = installer.load_manifest("cyberpunk_2077")
    staging_before = {
        str(path.relative_to(staging_dir)): path.read_bytes()
        for path in staging_dir.rglob("*") if path.is_file()
    }
    backup_before = backup.read_bytes()
    real_copy2 = __import__("shutil").copy2

    def partial_backup_copy(source, target, *args, **kwargs):
        if Path(source) == backup:
            Path(target).write_text("PARTIAL")
            raise OSError("injected partial backup copy")
        return real_copy2(source, target, *args, **kwargs)

    with patch("lsmm.engines.red4.shutil.copy2", side_effect=partial_backup_copy):
        with pytest.raises(OSError, match="injected partial backup copy"):
            engine.install(replacement, mod_name="Same")

    assert not destination.exists() and not destination.is_symlink()
    assert installer.load_manifest("cyberpunk_2077") == manifest_before
    assert {
        str(path.relative_to(staging_dir)): path.read_bytes()
        for path in staging_dir.rglob("*") if path.is_file()
    } == staging_before
    assert backup.read_bytes() == backup_before
    assert not list(destination.parent.glob(f".{destination.name}.restore-*"))


def test_disabled_staged_uninstall_partial_backup_restore_is_atomic(engine, tmp_path):
    archive = make_zip(tmp_path / "partial-uninstall.zip", {"shared.archive": "mod"})
    engine.install(archive, mod_name="Owner")
    engine.disable_mod("Owner")
    destination = engine.game_root / "archive/pc/mod/shared.archive"
    backup = tmp_path / "backups/cyberpunk_2077/Owner/shared.archive"
    backup.parent.mkdir(parents=True)
    backup.write_text("user original")
    manifest = installer.load_manifest("cyberpunk_2077")
    manifest["Owner"]["backups"] = {str(destination.absolute()): str(backup)}
    installer.save_manifest(manifest, "cyberpunk_2077")
    staging_dir = tmp_path / "staging/cyberpunk_2077/Owner"
    manifest_before = installer.load_manifest("cyberpunk_2077")
    staging_before = {
        str(path.relative_to(staging_dir)): path.read_bytes()
        for path in staging_dir.rglob("*") if path.is_file()
    }
    backup_before = backup.read_bytes()
    real_copy2 = __import__("shutil").copy2

    def partial_backup_copy(source, target, *args, **kwargs):
        if Path(source) == backup:
            Path(target).write_text("PARTIAL")
            raise OSError("injected partial uninstall copy")
        return real_copy2(source, target, *args, **kwargs)

    with patch("lsmm.engines.red4.shutil.copy2", side_effect=partial_backup_copy):
        with pytest.raises(OSError, match="injected partial uninstall copy"):
            engine.uninstall("Owner")

    assert not destination.exists() and not destination.is_symlink()
    assert installer.load_manifest("cyberpunk_2077") == manifest_before
    assert {
        str(path.relative_to(staging_dir)): path.read_bytes()
        for path in staging_dir.rglob("*") if path.is_file()
    } == staging_before
    assert backup.read_bytes() == backup_before
    assert not list(destination.parent.glob(f".{destination.name}.restore-*"))


def test_failed_takeover_rollback_retains_quarantine_and_reports_path(engine, tmp_path):
    first = make_zip(tmp_path / "rollback-retain-first.zip", {"shared.archive": "old"})
    second = make_zip(tmp_path / "rollback-retain-second.zip", {"shared.archive": "new"})
    engine.install(first, mod_name="First")
    original_rename = Path.rename

    def fail_source_restore(path, target):
        if ".takeover-" in str(path) and "/sources/" in str(path):
            raise OSError("restore blocked")
        return original_rename(path, target)

    with patch("lsmm.engines.red4.record_install", side_effect=RuntimeError("commit failed")), \
         patch.object(Path, "rename", fail_source_restore):
        with pytest.raises(RuntimeError, match=r"rollback.*failed.*\.takeover-"):
            engine.install(second, mod_name="Second", force=True)

    quarantines = list((tmp_path / "staging/cyberpunk_2077").glob(".Second.takeover-*"))
    assert len(quarantines) == 1
    assert (quarantines[0] / "sources/First/archive/pc/mod/shared.archive").read_text() == "old"


def test_staged_uninstall_with_occupied_backup_destination_is_non_destructive(engine, tmp_path):
    archive = make_zip(tmp_path / "backup-owner.zip", {"shared.archive": "managed"})
    engine.install(archive, mod_name="Owner")
    destination = engine.game_root / "archive/pc/mod/shared.archive"
    backup = tmp_path / "backups/cyberpunk_2077/Owner/shared.archive"
    backup.parent.mkdir(parents=True)
    backup.write_text("original")
    manifest = installer.load_manifest("cyberpunk_2077")
    manifest["Owner"]["backups"] = {str(destination.absolute()): str(backup)}
    installer.save_manifest(manifest, "cyberpunk_2077")
    destination.unlink()
    destination.write_text("foreign occupant")

    with pytest.raises(ConflictError, match="occupied|unmanaged"):
        engine.uninstall("Owner")

    assert destination.read_text() == "foreign occupant"
    assert backup.read_text() == "original"
    assert "Owner" in installer.load_manifest("cyberpunk_2077")
    assert (tmp_path / "staging/cyberpunk_2077/Owner").exists()


def test_force_rejects_ambiguous_multiple_manifest_owners(engine, tmp_path):
    first = make_zip(tmp_path / "multi-first.zip", {"shared.archive": "first"})
    winner = make_zip(tmp_path / "multi-winner.zip", {"shared.archive": "winner"})
    engine.install(first, mod_name="First")
    destination = engine.game_root / "archive/pc/mod/shared.archive"
    manifest = installer.load_manifest("cyberpunk_2077")
    manifest["Duplicate"] = {
        "archive": str(tmp_path / "duplicate.zip"),
        "files": [str(destination.absolute())],
        "game": "cyberpunk_2077",
        "backups": {},
    }
    installer.save_manifest(manifest, "cyberpunk_2077")
    manifest_before = installer.load_manifest("cyberpunk_2077")

    with pytest.raises(ConflictError, match="ambiguous|multiple"):
        engine.install(winner, mod_name="Winner", force=True)

    assert destination.read_text() == "first"
    assert installer.load_manifest("cyberpunk_2077") == manifest_before


def test_force_prunes_resolved_staging_source_from_old_owner_manifest(engine, tmp_path):
    first = make_zip(tmp_path / "prune-first.zip", {"shared.archive": "first"})
    winner = make_zip(tmp_path / "prune-winner.zip", {"shared.archive": "winner"})
    engine.install(first, mod_name="First")
    old_source = tmp_path / "staging/cyberpunk_2077/First/archive/pc/mod/shared.archive"
    destination = engine.game_root / "archive/pc/mod/shared.archive"
    # Older LSMM versions recorded the resolved symlink target, the staged file.
    manifest = installer.load_manifest("cyberpunk_2077")
    manifest["First"]["files"].append(str(old_source.resolve()))
    installer.save_manifest(manifest, "cyberpunk_2077")

    engine.install(winner, mod_name="Winner", force=True)

    files = installer.load_manifest("cyberpunk_2077")["First"]["files"]
    assert str(old_source.absolute()) not in files
    assert str(destination.absolute()) not in files


def test_force_rejects_invalid_manifest_owner_before_filesystem_changes(engine, tmp_path):
    destination = engine.game_root / "archive/pc/mod/shared.archive"
    destination.parent.mkdir(parents=True)
    destination.write_text("tracked")
    installer.save_manifest({
        "../escape": {
            "archive": str(tmp_path / "bad.zip"),
            "files": [str(destination.absolute())],
            "game": "cyberpunk_2077",
            "backups": {},
        }
    }, "cyberpunk_2077")
    winner = make_zip(tmp_path / "invalid-owner-winner.zip", {"shared.archive": "winner"})

    with pytest.raises((ConflictError, ValueError), match="Invalid|invalid|ambiguous"):
        engine.install(winner, mod_name="Winner", force=True)

    assert destination.read_text() == "tracked"
    assert not list((tmp_path / "staging/cyberpunk_2077").glob(".Winner.takeover-*"))


@pytest.mark.parametrize("dll", ["RED4ext.dll", "red4ext.dll"])
def test_framework_check_path_points_into_lowercase_red4ext_folder(engine, dll):
    """The Mod Engine page used to check "<game>/RED4ext", which does not exist on Linux."""
    core = engine.game_root / "red4ext" / dll
    core.parent.mkdir(parents=True)
    core.write_bytes(b"dll")
    assert engine.framework_check_path() == core
    assert engine.framework_check_path().exists()


def test_framework_check_path_before_install_names_the_real_location(engine):
    assert engine.framework_check_path() == engine.game_root / "red4ext" / "RED4ext.dll"


@pytest.fixture()
def linked_engine(tmp_path, monkeypatch):
    """Steam library reached through a symlink, like ~/.steam/steam -> ~/.local/share/Steam."""
    real = tmp_path / "real-library"
    real.mkdir()
    link = tmp_path / "linked-library"
    link.symlink_to(real)
    monkeypatch.setattr("lsmm.engines.red4.find_library_for_app", lambda _: link)
    monkeypatch.setattr("lsmm.core.staging.STAGING_ROOT", tmp_path / "staging")
    monkeypatch.setattr(installer, "MANIFEST_PATH", tmp_path / "manifest.json")
    monkeypatch.setattr(installer, "ARCHIVES_DIR", tmp_path / "archives")
    monkeypatch.setattr(installer, "BACKUPS_DIR", tmp_path / "backups")
    return RED4Engine({"slug": "cyberpunk_2077", "steam_app_id": "1091500",
                       "install_subdir": "Cyberpunk 2077"})


def test_red4ext_upgrade_and_uninstall_through_symlinked_library(linked_engine):
    """Manifest paths are resolved; a symlinked library used to make upgrades fail."""
    engine = linked_engine
    _install_framework_release(engine, _framework_files("v1", **{"red4ext/dropped.txt": "x"}))
    _install_framework_release(engine, _framework_files("v2"), version="v2")
    assert (engine.game_root / "red4ext/red4ext.dll").read_text() == "core-v2"
    assert not (engine.game_root / "red4ext/dropped.txt").exists()

    engine.uninstall("RED4ext")
    assert not (engine.game_root / "red4ext").exists()
    assert "RED4ext" not in installer.load_manifest("cyberpunk_2077")


def test_red4ext_uninstall_restores_backup_through_symlinked_library(linked_engine):
    engine = linked_engine
    proxy = engine.game_root / "bin/x64/version.dll"
    proxy.parent.mkdir(parents=True)
    proxy.write_text("user-original")
    _install_framework_release(engine, _framework_files("v1"))
    engine.uninstall("RED4ext")
    assert proxy.read_text() == "user-original"


def _broken_staging_only_entry(engine, tmp_path):
    """Tony's state: the RED4ext entry points into a mod's staging folder, game files gone."""
    staged = tmp_path / "staging/cyberpunk_2077/RED4ext 2380 1.31.1"
    files = [staged / "red4ext/RED4ext.dll", staged / "bin/x64/winmm.dll"]
    for path in files:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("staged")
    installer.save_manifest({"RED4ext": {
        "archive": str(tmp_path / "red4ext.zip"), "archive_cache": None,
        "files": [str(path) for path in files], "game": "cyberpunk_2077", "backups": {},
        "nexus": {"source": "github", "version": "v1.31.1"},
    }}, "cyberpunk_2077")
    return files


def test_staging_only_red4ext_is_not_reported_installed(engine, tmp_path):
    _broken_staging_only_entry(engine, tmp_path)
    assert engine.is_framework_installed() is False


def test_reinstall_repairs_staging_only_red4ext_without_touching_staging(engine, tmp_path):
    staged = _broken_staging_only_entry(engine, tmp_path)
    _install_framework_release(engine, {
        "bin/x64/winmm.dll": "proxy", "red4ext/RED4ext.dll": "core",
    }, version="v1.31.1")
    assert (engine.game_root / "red4ext/RED4ext.dll").read_text() == "core"
    assert (engine.game_root / "bin/x64/winmm.dll").read_text() == "proxy"
    assert all(path.read_text() == "staged" for path in staged)
    files = installer.load_manifest("cyberpunk_2077")["RED4ext"]["files"]
    assert all(Path(f).is_relative_to(engine.game_root.resolve()) for f in files)


def test_uninstall_of_staging_only_red4ext_leaves_staging_alone(engine, tmp_path):
    staged = _broken_staging_only_entry(engine, tmp_path)
    engine.uninstall("RED4ext")
    assert "RED4ext" not in installer.load_manifest("cyberpunk_2077")
    assert all(path.exists() for path in staged)


def _two_versions(engine, tmp_path):
    old = make_zip(tmp_path / "old.zip", {"shared.archive": "old"})
    new = make_zip(tmp_path / "new.zip", {"shared.archive": "new"})
    engine.install(old, mod_name="Old", nexus_meta={"mod_id": 7})
    engine.install(new, mod_name="New", force=True)
    return engine.game_root / "archive/pc/mod/shared.archive"


def test_enable_restores_a_mod_emptied_by_a_forced_install(engine, tmp_path):
    destination = _two_versions(engine, tmp_path)
    engine.uninstall("New")
    assert not destination.exists()

    engine.enable_mod("Old")

    assert destination.read_text() == "old"
    assert hard_linked(destination)
    assert {m["name"]: m["active"] for m in engine.list_mods()} == {"Old": True}
    assert installer.load_manifest("cyberpunk_2077")["Old"]["nexus"] == {"mod_id": 7}


@pytest.mark.parametrize("disable_first", [False, True])
def test_enable_of_an_emptied_mod_names_the_mod_that_has_its_files(engine, tmp_path, disable_first):
    destination = _two_versions(engine, tmp_path)
    if disable_first:
        engine.disable_mod("New")

    with pytest.raises(ConflictError, match="New"):
        engine.enable_mod("Old")

    engine.enable_mod("New")
    assert destination.read_text() == "new"


def test_enable_of_an_emptied_mod_without_archive_fails_clearly(engine, tmp_path):
    _two_versions(engine, tmp_path)
    engine.uninstall("New")
    entry = installer.load_manifest("cyberpunk_2077")["Old"]
    for key in ("archive", "archive_cache"):
        Path(entry[key]).unlink(missing_ok=True)

    with pytest.raises(ValueError, match="install it again"):
        engine.enable_mod("Old")


def test_enable_of_an_emptied_fomod_mod_asks_for_a_new_install(engine, tmp_path, monkeypatch):
    _two_versions(engine, tmp_path)
    engine.uninstall("New")
    monkeypatch.setattr("lsmm.engines.red4.detect_fomod", lambda _path: object())

    with pytest.raises(ValueError, match="install it again"):
        engine.enable_mod("Old")


def test_bulk_enable_reports_an_emptied_mod_instead_of_success(engine, tmp_path):
    _two_versions(engine, tmp_path)
    engine.uninstall("New")

    failures = engine.set_mods_active(["Old"], True)

    assert "no files left" in str(failures["Old"])
