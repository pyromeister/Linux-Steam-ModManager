"""BepInEx engine tests (issue #90): framework setup, install, uninstall, activation."""
import io
import json
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest

from lsmm.core import net, staging
from lsmm.core.installer import ConflictError, load_manifest, record_install
from lsmm.engines import bepinex
from lsmm.engines.bepinex import BepInExEngine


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


@pytest.fixture()
def make_engine(tmp_path, monkeypatch, lsmm_data):
    monkeypatch.setattr(bepinex, "find_library_for_app", lambda _: tmp_path / "steam")

    def _make(**extra) -> BepInExEngine:
        profile = {"steam_app_id": "1", "install_subdir": "Game", "slug": "valheim", **extra}
        return BepInExEngine(profile)
    return _make


@pytest.fixture()
def engine(make_engine) -> BepInExEngine:
    return make_engine()


def install_core(engine: BepInExEngine, launch_script=True):
    (engine.game_root / "BepInEx" / "core").mkdir(parents=True)
    if launch_script:
        (engine.game_root / "run_bepinex.sh").write_text("#!/bin/sh\n")


# ── Construction, launch options, verify ─────────────────────────────────────

def test_build_selection(make_engine):
    assert make_engine()._bepinex_build == "linux_x64"
    assert make_engine(proton=True)._bepinex_build == "win_x64"
    assert make_engine(bepinex={"build": "win_x86"}, proton=True)._bepinex_build == "win_x86"
    custom = make_engine(bepinex={"plugins_dir": "Mods/plugins"})
    assert custom.plugins_dir == custom.game_root / "Mods/plugins"


def test_setup_launch_requires_framework(engine):
    with pytest.raises(RuntimeError, match="not installed"):
        engine.setup_launch()


def test_setup_launch_proton(make_engine):
    eng = make_engine(proton=True)
    install_core(eng, launch_script=False)
    assert eng.setup_launch() == 'WINEDLLOVERRIDES="winhttp=n,b" %command%'


def test_setup_launch_native_makes_script_executable(engine):
    install_core(engine)
    script = engine.game_root / "run_bepinex.sh"
    script.chmod(0o644)
    assert engine.setup_launch() == f'"{script}" %command%'
    assert script.stat().st_mode & 0o111


def test_setup_launch_native_missing_script(engine):
    install_core(engine, launch_script=False)
    with pytest.raises(RuntimeError, match="run_bepinex.sh"):
        engine.setup_launch()


def test_verify_messages(engine):
    warnings = engine.verify()
    assert any("Game not found" in w for w in warnings)
    assert any("BepInEx not installed" in w for w in warnings)
    install_core(engine, launch_script=False)
    assert any("run_bepinex.sh missing" in w for w in engine.verify())
    (engine.game_root / "run_bepinex.sh").write_text("")
    assert engine.verify() == []


# ── Framework setup (network mocked) ─────────────────────────────────────────

def release_json(names):
    return json.dumps({
        "tag_name": "v5.4.23",
        "assets": [{"name": n, "browser_download_url": f"https://github.com/dl/{n}"} for n in names],
    }).encode()


def test_setup_framework_downloads_extracts_and_records(engine):
    payload = zip_bytes({
        "BepInEx/core/BepInEx.dll": b"core",
        "run_bepinex.sh": b"#!/bin/sh",
        "doorstop_config.ini": b"[General]",
    })
    responses = [FakeResponse(release_json(["BepInEx_win_x64_5.4.23.zip", "BepInEx_linux_x64_5.4.23.zip"])),
                 FakeResponse(payload)]
    with patch.object(net, "urlopen", side_effect=responses) as urlopen:
        assert engine.setup_framework() == "v5.4.23"
    assert urlopen.call_args_list[1].args[0].full_url.endswith("BepInEx_linux_x64_5.4.23.zip")
    assert engine.is_framework_installed()
    entry = load_manifest("valheim")["BepInEx"]
    assert entry["nexus"] == {"source": "github", "version": "v5.4.23"}
    assert len(entry["files"]) == 3
    assert {m["name"]: m["kind"] for m in engine.list_mods()}["BepInEx"] == "framework"


def test_setup_framework_no_matching_asset(engine):
    with patch.object(net, "urlopen", return_value=FakeResponse(release_json(["BepInEx_win_x86.zip"]))):
        with pytest.raises(RuntimeError, match="No asset matching 'linux_x64'"):
            engine.setup_framework()


def test_setup_framework_http_error(engine):
    import urllib.error
    err = urllib.error.HTTPError("https://api.github.com", 403, "rate limited", {}, io.BytesIO(b"slow down"))
    with patch.object(net, "urlopen", side_effect=err):
        with pytest.raises(RuntimeError, match="GitHub API error 403"):
            engine.setup_framework()


# ── Install ──────────────────────────────────────────────────────────────────

def test_install_flat_archive_is_staged_and_linked(engine, tmp_path):
    archive = make_zip(tmp_path / "CoolPlugin.zip", {"CoolPlugin.dll": b"dll", "config.cfg": b"x"})
    engine.install(archive, "CoolPlugin")
    link = engine.plugins_dir / "CoolPlugin"
    assert link.is_symlink()
    assert (link / "CoolPlugin.dll").read_bytes() == b"dll"
    assert staging.is_staged("valheim", "CoolPlugin")
    mods = {m["name"]: m for m in engine.list_mods()}
    assert mods["CoolPlugin"]["active"] is True


def test_install_bepinex_layout_goes_to_game_root(engine, tmp_path):
    files = {"BepInEx/plugins/Pack/Pack.dll": b"dll", "BepInEx/plugins/Pack/icon.png": b"png",
             "BepInEx/config/pack.cfg": b"cfg"}
    archive = make_zip(tmp_path / "Pack.zip", files)
    engine.install(archive, "Pack")
    # lowercase plugins/ is kept (BepInEx only loads that) and assets are not dropped
    assert (engine.game_root / "BepInEx/plugins/Pack/Pack.dll").exists()
    assert (engine.game_root / "BepInEx/plugins/Pack/icon.png").exists()
    assert (engine.game_root / "BepInEx/config/pack.cfg").exists()
    assert not staging.is_staged("valheim", "Pack")
    assert "Pack" in load_manifest("valheim")


def test_install_conflict_with_other_mod(engine, tmp_path):
    a = make_zip(tmp_path / "A.zip", {"BepInEx/config/shared.cfg": b"a"})
    b = make_zip(tmp_path / "B.zip", {"BepInEx/config/shared.cfg": b"b"})
    engine.install(a, "A")
    with pytest.raises(ConflictError):
        engine.install(b, "B")
    engine.install(b, "B", force=True)
    assert (engine.game_root / "BepInEx/config/shared.cfg").read_bytes() == b"b"


def test_install_copy_mode(engine, tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "supports_staging", False)
    archive = make_zip(tmp_path / "Flat.zip", {"Flat.dll": b"dll"})
    engine.install(archive, "Flat")
    assert (engine.plugins_dir / "Flat.dll").exists()
    assert not (engine.plugins_dir / "Flat.dll").is_symlink()


# ── Uninstall ────────────────────────────────────────────────────────────────

def test_uninstall_staged(engine, tmp_path):
    engine.install(make_zip(tmp_path / "P.zip", {"P.dll": b"dll"}), "P")
    engine.uninstall("P")
    assert not (engine.plugins_dir / "P").exists()
    assert not staging.is_staged("valheim", "P")
    assert "P" not in load_manifest("valheim")


def test_uninstall_restores_backup_and_cleans_empty_dirs(engine, tmp_path):
    cfg = engine.game_root / "BepInEx/config/shared.cfg"
    cfg.parent.mkdir(parents=True)
    cfg.write_text("original")
    files = {"BepInEx/config/shared.cfg": b"modded", "BepInEx/plugins/A/A.dll": b"dll"}
    engine.install(make_zip(tmp_path / "A.zip", files), "A", force=True)
    assert cfg.read_text() == "modded"
    engine.uninstall("A")
    assert cfg.read_text() == "original"
    assert not (engine.game_root / "BepInEx/plugins/A").exists()
    assert "A" not in load_manifest("valheim")


def test_uninstall_removes_disabled_dll(engine, tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "supports_staging", False)
    engine.install(make_zip(tmp_path / "F.zip", {"F.dll": b"dll"}), "F")
    engine.disable_mod("F")
    engine.uninstall("F")
    assert not (engine.plugins_dir / "F.dll.disabled").exists()
    assert "F" not in load_manifest("valheim")


def test_uninstall_untracked_dll_and_unknown(engine):
    engine.plugins_dir.mkdir(parents=True)
    (engine.plugins_dir / "Loose.dll.disabled").write_bytes(b"x")
    engine.uninstall("Loose")
    assert not (engine.plugins_dir / "Loose.dll.disabled").exists()
    engine.uninstall("Ghost")  # no error


def test_uninstall_untracked_framework(engine):
    install_core(engine)
    for name in ("doorstop_config.ini", "libdoorstop.so"):
        (engine.game_root / name).write_text("")
    engine.uninstall("BepInEx")
    assert not (engine.game_root / "BepInEx").exists()
    assert not (engine.game_root / "run_bepinex.sh").exists()
    assert not (engine.game_root / "libdoorstop.so").exists()


# ── List / activation ────────────────────────────────────────────────────────

def test_list_untracked_framework_and_dlls(engine):
    install_core(engine)
    engine.plugins_dir.mkdir(parents=True)
    (engine.plugins_dir / "Loose.dll").write_bytes(b"x")
    (engine.plugins_dir / "Off.dll.disabled").write_bytes(b"x")
    mods = {m["name"]: m for m in engine.list_mods()}
    assert mods["BepInEx"]["untracked"] is True
    assert mods["Loose"] == {"name": "Loose", "active": True, "plugins": [], "kind": "se_plugin"}
    assert mods["Off"]["active"] is False


def test_list_skips_other_games(engine, tmp_path):
    record_install("Other", tmp_path / "x.zip", [], game_slug="lethalcompany")
    assert engine.list_mods() == []


def test_staged_disable_enable(engine, tmp_path):
    engine.install(make_zip(tmp_path / "P.zip", {"P.dll": b"dll"}), "P")
    engine.disable_mod("P")
    assert not (engine.plugins_dir / "P").exists()
    assert {m["name"]: m for m in engine.list_mods()}["P"]["active"] is False
    engine.enable_mod("P")
    assert (engine.plugins_dir / "P").is_symlink()


def test_copy_mode_disable_enable_including_uppercase_dll(engine, tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "supports_staging", False)
    engine.install(make_zip(tmp_path / "F.zip", {"F.dll": b"dll", "G.DLL": b"dll"}), "F")
    engine.disable_mod("F")
    assert (engine.plugins_dir / "F.dll.disabled").exists()
    assert (engine.plugins_dir / "G.DLL.disabled").exists()
    assert {m["name"]: m for m in engine.list_mods()}["F"]["active"] is False
    engine.enable_mod("F")
    assert (engine.plugins_dir / "F.dll").exists()
    assert (engine.plugins_dir / "G.DLL").exists()


def test_untracked_dll_disable_enable(engine):
    engine.plugins_dir.mkdir(parents=True)
    (engine.plugins_dir / "Loose.dll").write_bytes(b"x")
    engine.disable_mod("Loose")
    assert (engine.plugins_dir / "Loose.dll.disabled").exists()
    engine.enable_mod("Loose")
    assert (engine.plugins_dir / "Loose.dll").exists()


def test_framework_check_path_defaults_to_framework_folder(make_engine):
    engine = make_engine()
    assert engine.framework_check_path() == engine.game_root / "BepInEx"
