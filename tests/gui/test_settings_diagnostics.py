"""Settings page: log level selector and log export (issues #72, #75)."""
import zipfile
from unittest.mock import MagicMock

import pytest

pytestmark = pytest.mark.gui

try:
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gtk  # noqa: F401
except (ImportError, ValueError) as exc:
    pytest.skip(f"GTK4/libadwaita not available: {exc}", allow_module_level=True)

from lsmm.core import config, logsetup  # noqa: E402
from lsmm.gui.dialogs import settings  # noqa: E402


@pytest.fixture()
def app_dirs(tmp_path, monkeypatch, lsmm_data):
    monkeypatch.setattr(config, "APP_CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(config, "LOG_PATH", tmp_path / "lsmm.log")
    monkeypatch.setattr(config, "_STEAM_CANDIDATES", [])
    return tmp_path


def _find(widget, cls, title):
    stack = [widget]
    while stack:
        w = stack.pop()
        if isinstance(w, cls) and getattr(w, "get_title", lambda: None)() == title:
            return w
        child = w.get_first_child()
        while child is not None:
            stack.append(child)
            child = child.get_next_sibling()
    return None


def test_log_level_row_saves_choice(app_dirs):
    page = settings.build_settings_panel(MagicMock())
    row = _find(page, Adw.ComboRow, "Log level")
    assert row is not None
    assert row.get_selected() == logsetup.LEVELS.index("DEBUG")
    row.set_selected(logsetup.LEVELS.index("ERROR"))
    assert logsetup.get_log_level() == "ERROR"


def test_export_target_writes_zip_and_toasts(app_dirs, tmp_path):
    window = MagicMock()
    window.activity_lines = lambda: ["12:00 Installed SkyUI"]
    target = MagicMock()
    target.get_path.return_value = str(tmp_path / "out.zip")
    file_dialog = MagicMock()
    file_dialog.save_finish.return_value = target
    settings._on_export_target(window, file_dialog, None)
    window._toast.assert_called_once_with("Logs exported: out.zip")
    with zipfile.ZipFile(tmp_path / "out.zip") as z:
        assert "activity.txt" in z.namelist()


def test_export_cancelled_does_nothing(app_dirs):
    window = MagicMock()
    file_dialog = MagicMock()
    file_dialog.save_finish.side_effect = Exception("dismissed")
    settings._on_export_target(window, file_dialog, None)
    window._toast.assert_not_called()
