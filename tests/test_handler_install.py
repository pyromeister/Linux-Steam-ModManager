"""Install handler tests (issue #86). GTK is not needed: GLib and threads are faked."""
import zipfile
from unittest.mock import MagicMock

import pytest

from lsmm.core.installer import ConflictError, load_manifest, record_install
from lsmm.gui.handlers import install as handler


class SyncThread:
    """Runs the target immediately instead of in a background thread."""

    def __init__(self, target=None, args=(), kwargs=None, daemon=None):
        self._target, self._args, self._kwargs = target, args, kwargs or {}

    def start(self):
        self._target(*self._args, **self._kwargs)


@pytest.fixture(autouse=True)
def sync_gui(monkeypatch):
    glib = MagicMock()
    glib.idle_add.side_effect = lambda fn, *a: fn(*a)
    monkeypatch.setattr(handler, "_glib", lambda: glib)
    monkeypatch.setattr(handler.threading, "Thread", SyncThread)
    monkeypatch.setattr(handler, "detect_fomod", lambda path: None)
    monkeypatch.setattr(handler, "get_nexus_api_key", lambda: None)


@pytest.fixture()
def window():
    win = MagicMock()
    win._installing = False
    return win


def toasts(win) -> list[str]:
    """Plain toasts and "Details" toasts, in call order."""
    return [c.args[0] for c in win.mock_calls if c[0] in ("_toast", "_toast_details")]


# ── _install_one ─────────────────────────────────────────────────────────────

def test_install_one_passes_staging_only_to_staging_engines(window, tmp_path):
    archive = tmp_path / "m.zip"
    engine = MagicMock(supports_staging=True)
    assert handler._install_one(window, archive, engine) is True
    engine.install.assert_called_once_with(archive, fomod_files=None, staging=True)

    plain = MagicMock(supports_staging=False)
    handler._install_one(window, archive, plain)
    plain.install.assert_called_once_with(archive, fomod_files=None)


def test_install_one_conflict_confirmed_forces(window, tmp_path, monkeypatch):
    engine = MagicMock(supports_staging=False)
    engine.install.side_effect = [ConflictError([("a.esp", "Other")]), None]
    monkeypatch.setattr(handler, "ask_conflict", lambda w, c, n: True)
    assert handler._install_one(window, tmp_path / "m.zip", engine) is True
    assert engine.install.call_args.kwargs["force"] is True


def test_install_one_conflict_declined_skips(window, tmp_path, monkeypatch):
    engine = MagicMock(supports_staging=False)
    engine.install.side_effect = ConflictError([("a.esp", "Other")])
    monkeypatch.setattr(handler, "ask_conflict", lambda w, c, n: False)
    assert handler._install_one(window, tmp_path / "m.zip", engine) is False
    assert engine.install.call_count == 1


def test_install_one_force_failure_toasts(window, tmp_path, monkeypatch):
    engine = MagicMock(supports_staging=False)
    engine.install.side_effect = [ConflictError([("a", "b")]), RuntimeError("disk full")]
    monkeypatch.setattr(handler, "ask_conflict", lambda w, c, n: True)
    assert handler._install_one(window, tmp_path / "m.zip", engine) is False
    assert "disk full" in toasts(window)[-1]


def test_install_one_error_toasts(window, tmp_path):
    engine = MagicMock(supports_staging=False)
    engine.install.side_effect = ValueError("Unsupported archive format: .exe")
    assert handler._install_one(window, tmp_path / "m.exe", engine) is False
    assert toasts(window) == ["Failed: m.exe — Unsupported archive format: .exe"]


def test_install_one_fomod_cancel_skips_install(window, tmp_path, monkeypatch):
    engine = MagicMock(supports_staging=False)
    monkeypatch.setattr(handler, "detect_fomod", lambda p: object())
    monkeypatch.setattr(handler, "ask_fomod", lambda w, c: None)
    assert handler._install_one(window, tmp_path / "m.zip", engine) is False
    engine.install.assert_not_called()


def test_install_one_fomod_selection_is_passed(window, tmp_path, monkeypatch):
    engine = MagicMock(supports_staging=False)
    files = [("src/a.esp", "a.esp")]
    monkeypatch.setattr(handler, "detect_fomod", lambda p: object())
    monkeypatch.setattr(handler, "ask_fomod", lambda w, c: files)
    assert handler._install_one(window, tmp_path / "m.zip", engine) is True
    engine.install.assert_called_once_with(tmp_path / "m.zip", fomod_files=files)


@pytest.mark.parametrize("engine_name", ["bepinex", "modfolder", "rimworld"])
def test_install_one_with_real_staging_engines(window, tmp_path, monkeypatch, lsmm_data, engine_name):
    """Regression: the GUI passes staging=True; these engines used to reject it with a TypeError."""
    import importlib
    module = importlib.import_module(f"lsmm.engines.{engine_name}")
    monkeypatch.setattr(module, "find_library_for_app", lambda _: tmp_path / "steam")
    if hasattr(module, "get_path_overrides"):
        monkeypatch.setattr(module, "get_path_overrides", lambda _: {})
    if engine_name == "rimworld":
        monkeypatch.setattr(module, "MODSCONFIG_PATH", tmp_path / "missing.xml")
    cls = {"bepinex": "BepInExEngine", "modfolder": "ModFolderEngine", "rimworld": "RimWorldEngine"}[engine_name]
    engine = getattr(module, cls)({"steam_app_id": "1", "install_subdir": "G", "slug": engine_name})

    archive = tmp_path / "CoolMod.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("CoolMod/About/About.xml", "<ModMetaData><packageId>a.b</packageId></ModMetaData>")
        z.writestr("CoolMod/Cool.dll", b"dll")
    assert handler._install_one(window, archive, engine) is True, toasts(window)
    assert load_manifest(engine_name)


# ── install_batch ────────────────────────────────────────────────────────────

def test_install_batch_reports_summary(window, tmp_path, monkeypatch):
    results = iter([True, False, True])
    monkeypatch.setattr(handler, "_install_one", lambda w, p, e: next(results))
    paths = [tmp_path / f"{n}.zip" for n in "abc"]
    handler.install_batch(window, paths)
    assert window._installing is False
    assert toasts(window)[-1] == "Installed 2/3 — 1 failed"
    window._refresh_all.assert_called()
    window._progress_done.assert_called_once()


def test_install_batch_single_file_no_summary_toast(window, tmp_path, monkeypatch):
    monkeypatch.setattr(handler, "_install_one", lambda w, p, e: True)
    handler.install_batch(window, [tmp_path / "a.zip"])
    assert toasts(window) == []


def test_install_batch_refuses_while_busy(window, tmp_path, monkeypatch):
    window._installing = True
    called = []
    monkeypatch.setattr(handler, "_install_one", lambda *a: called.append(a))
    handler.install_batch(window, [tmp_path / "a.zip"])
    assert called == []
    assert toasts(window) == ["Installation already in progress"]


# ── do_uninstall ─────────────────────────────────────────────────────────────

def test_do_uninstall_success(window):
    handler.do_uninstall(window, "CoolMod")
    window.engine.uninstall.assert_called_once_with("CoolMod")
    assert toasts(window) == ["Uninstalled: CoolMod"]
    window._update_setup_btn.assert_called_once()


def test_do_uninstall_failure_is_reported(window):
    window.engine.uninstall.side_effect = PermissionError("read-only file system")
    handler.do_uninstall(window, "CoolMod")
    assert toasts(window) == ["Uninstall failed: CoolMod — read-only file system"]
    window._refresh_all.assert_called_once()


# ── _enrich_from_md5 ─────────────────────────────────────────────────────────

@pytest.fixture()
def nexus_ready(window, monkeypatch, lsmm_data, tmp_path):
    monkeypatch.setattr(handler, "get_nexus_api_key", lambda: "key")
    monkeypatch.setattr(handler, "md5_file", lambda p: "abc")
    window.engine.profile = {"nexus_domain": "skyrimspecialedition"}
    window.engine.game_slug = "skyrimse"
    record_install("CoolMod", tmp_path / "CoolMod.zip", [], game_slug="skyrimse")
    return window


def test_enrich_from_md5_adds_nexus_meta(nexus_ready, tmp_path, monkeypatch):
    hit = {"mod_id": 1, "file_id": 2, "version": "1.0", "url": "https://nexusmods.com/x"}
    monkeypatch.setattr(handler, "search_by_md5", lambda d, m, k: hit)
    handler._enrich_from_md5(nexus_ready, tmp_path / "CoolMod.zip", "CoolMod")
    assert load_manifest("skyrimse")["CoolMod"]["nexus"] == hit
    nexus_ready._refresh_mods.assert_called_once()


def test_enrich_from_md5_keeps_existing_meta(nexus_ready, tmp_path, monkeypatch):
    from lsmm.core.installer import save_manifest
    manifest = load_manifest("skyrimse")
    manifest["CoolMod"]["nexus"] = {"mod_id": 99}
    save_manifest(manifest, "skyrimse")
    monkeypatch.setattr(handler, "search_by_md5", lambda d, m, k: {"mod_id": 1, "file_id": 2})
    handler._enrich_from_md5(nexus_ready, tmp_path / "CoolMod.zip", "CoolMod")
    assert load_manifest("skyrimse")["CoolMod"]["nexus"] == {"mod_id": 99}


def test_enrich_from_md5_tolerates_lookup_errors(nexus_ready, tmp_path, monkeypatch):
    def boom(*a):
        raise OSError("offline")
    monkeypatch.setattr(handler, "search_by_md5", boom)
    handler._enrich_from_md5(nexus_ready, tmp_path / "CoolMod.zip", "CoolMod")
    assert "nexus" not in load_manifest("skyrimse")["CoolMod"]


def test_enrich_from_md5_skips_without_key_or_domain(window, tmp_path, monkeypatch):
    search = MagicMock()
    monkeypatch.setattr(handler, "search_by_md5", search)
    handler._enrich_from_md5(window, tmp_path / "x.zip", "x")  # no API key
    monkeypatch.setattr(handler, "get_nexus_api_key", lambda: "key")
    window.engine.profile = {}
    handler._enrich_from_md5(window, tmp_path / "x.zip", "x")  # no nexus_domain
    search.assert_not_called()


# ── activity log + "Details" toasts (#73, #74) ───────────────────────────────

def test_install_records_activity(window, tmp_path):
    from lsmm.core.activity import ACTIVITY, OK
    window._game_slug = "skyrimse"
    handler._install_one(window, tmp_path / "m.zip", MagicMock(supports_staging=False))
    entry = ACTIVITY.entries()[0]
    assert (entry.action, entry.target, entry.status, entry.game) == ("Install", "m.zip", OK, "skyrimse")


def test_install_failure_records_details_and_offers_details_toast(window, tmp_path):
    from lsmm.core.activity import ACTIVITY, ERROR
    engine = MagicMock(supports_staging=False)
    engine.install.side_effect = RuntimeError("disk full")
    handler._install_one(window, tmp_path / "m.zip", engine)
    entry = ACTIVITY.entries()[0]
    assert entry.status == ERROR and "RuntimeError: disk full" in entry.details
    window._toast_details.assert_called_once_with("Failed: m.zip — disk full", entry)


def test_declined_conflict_and_cancelled_fomod_are_warnings(window, tmp_path, monkeypatch):
    from lsmm.core.activity import ACTIVITY, WARNING
    engine = MagicMock(supports_staging=False)
    engine.install.side_effect = ConflictError([("a.esp", "Other")])
    monkeypatch.setattr(handler, "ask_conflict", lambda w, c, n: False)
    handler._install_one(window, tmp_path / "a.zip", engine)
    monkeypatch.setattr(handler, "detect_fomod", lambda path: object())
    monkeypatch.setattr(handler, "ask_fomod", lambda w, c: None)
    handler._install_one(window, tmp_path / "b.zip", engine)
    fomod, conflict = ACTIVITY.entries()
    assert conflict.status == fomod.status == WARNING
    assert "1 conflicting file" in conflict.message
    assert "FOMOD" in fomod.message


def test_uninstall_records_activity(window):
    from lsmm.core.activity import ACTIVITY, ERROR, OK
    handler.do_uninstall(window, "Good")
    window.engine.uninstall.side_effect = OSError("read-only file system")
    handler.do_uninstall(window, "Bad")
    bad, good = ACTIVITY.entries()
    assert (good.target, good.status) == ("Good", OK)
    assert (bad.target, bad.status) == ("Bad", ERROR)


# ── replace_mod (updates, #74 follow-up) ─────────────────────────────────────

def test_replace_mod_keeps_name_and_new_nexus_meta(window, tmp_path):
    engine = MagicMock(supports_staging=True)
    new = tmp_path / "Cool-2.0.zip"
    meta = {"game_domain": "skyrimspecialedition", "mod_id": 1, "file_id": 9, "version": "2.0"}
    handler.replace_mod(window, engine, "Cool", new, meta)
    engine.uninstall.assert_called_once_with("Cool")
    engine.install.assert_called_once_with(new, mod_name="Cool", force=True, nexus_meta=meta,
                                           fomod_files=None, staging=True)


def test_replace_mod_restores_old_version_when_new_install_fails(window, tmp_path, lsmm_data):
    old = tmp_path / "Cool-1.0.zip"
    old.write_bytes(b"old")
    record_install("Cool", old, [], game_slug="g", archive_cache=old,
                   nexus_meta={"mod_id": 1, "file_id": 5, "version": "1.0"})
    engine = MagicMock(supports_staging=False, game_slug="g")
    engine.install.side_effect = [RuntimeError("broken archive"), None]
    with pytest.raises(RuntimeError, match="broken archive"):
        handler.replace_mod(window, engine, "Cool", tmp_path / "Cool-2.0.zip", {"file_id": 9})
    restore = engine.install.call_args_list[1]
    assert restore.args == (old,)
    assert restore.kwargs["mod_name"] == "Cool"
    assert restore.kwargs["nexus_meta"]["file_id"] == 5


def test_replace_mod_cancelled_fomod_leaves_old_version(window, tmp_path, monkeypatch):
    engine = MagicMock(supports_staging=False)
    monkeypatch.setattr(handler, "detect_fomod", lambda path: object())
    monkeypatch.setattr(handler, "ask_fomod", lambda w, c: None)
    with pytest.raises(RuntimeError, match="FOMOD"):
        handler.replace_mod(window, engine, "Cool", tmp_path / "new.zip", None)
    engine.uninstall.assert_not_called()
    engine.install.assert_not_called()
