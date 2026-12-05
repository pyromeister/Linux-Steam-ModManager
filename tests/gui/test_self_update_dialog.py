"""Update dialog for git checkouts (lsmm.gui.dialogs.self_update)."""
import pytest

pytestmark = pytest.mark.gui

try:
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gtk  # noqa: F401
except (ImportError, ValueError) as exc:
    pytest.skip(f"GTK4/libadwaita not available: {exc}", allow_module_level=True)

from lsmm.core import config, selfupdate  # noqa: E402
from lsmm.gui.dialogs import self_update  # noqa: E402


@pytest.fixture()
def dialogs(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "APP_CONFIG_PATH", tmp_path / "config.json")
    shown = []
    monkeypatch.setattr(Adw.MessageDialog, "present", lambda d: shown.append(d))
    return shown


def _status(**kw):
    base = dict(branch="main", upstream="origin/main", behind=2, remote_head="f" * 40,
                commits=["Fix a", "Add b"])
    base.update(kw)
    return selfupdate.GitStatus(**base)


def test_dialog_lists_commits_and_skip_snoozes(dialogs):
    self_update.show_git_update_dialog(None, "/repo", _status())
    dialog = dialogs[0]
    assert "• Fix a" in dialog.get_body()
    assert dialog.has_response("update")
    dialog.response("never")
    assert config.is_update_snoozed("f" * 40)


def test_dialog_without_update_button_when_blocked(dialogs):
    self_update.show_git_update_dialog(None, "/repo", _status(problem="You have local changes"))
    dialog = dialogs[0]
    assert not dialog.has_response("update")
    assert "local changes" in dialog.get_body()


def test_restart_dialog_asks_for_manual_dependencies(dialogs):
    result = selfupdate.UpdateResult("a" * 40, "b" * 40, ["requirements.txt"],
                                     deps="manual", deps_message="pip install -r x")
    self_update._show_restart_dialog(None, result)
    dialog = dialogs[0]
    assert not dialog.has_response("restart")
    assert "pip install -r x" in dialog.get_body()


def test_restart_dialog_offers_restart(dialogs, monkeypatch):
    restarted = []
    monkeypatch.setattr(selfupdate, "restart", lambda: restarted.append(True))
    result = selfupdate.UpdateResult("a" * 40, "b" * 40, ["app.py"])
    self_update._show_restart_dialog(None, result)
    dialogs[0].response("restart")
    assert restarted == [True]
