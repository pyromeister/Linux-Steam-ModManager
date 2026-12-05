"""Opening URIs without the browser's console output reaching LSMM."""
import subprocess
from unittest.mock import MagicMock

import pytest

from lsmm.core import desktop


@pytest.fixture()
def popen(monkeypatch):
    mock = MagicMock()
    monkeypatch.setattr(desktop.subprocess, "Popen", mock)
    return mock


def test_xdg_open_runs_detached_and_silent(monkeypatch, popen):
    monkeypatch.setattr(desktop.shutil, "which", lambda name: f"/usr/bin/{name}")
    assert desktop.open_uri("https://example.org") is True
    args, kwargs = popen.call_args
    assert args[0] == ["xdg-open", "https://example.org"]
    assert kwargs["stdout"] is subprocess.DEVNULL
    assert kwargs["stderr"] is subprocess.DEVNULL
    assert kwargs["stdin"] is subprocess.DEVNULL
    assert kwargs["start_new_session"] is True


def test_gio_open_is_the_fallback(monkeypatch, popen):
    monkeypatch.setattr(desktop.shutil, "which", lambda name: "/usr/bin/gio" if name == "gio" else None)
    assert desktop.open_uri("steam://rungameid/1") is True
    assert popen.call_args.args[0] == ["gio", "open", "steam://rungameid/1"]


def test_failed_opener_tries_the_next(monkeypatch, popen):
    monkeypatch.setattr(desktop.shutil, "which", lambda name: f"/usr/bin/{name}")
    popen.side_effect = [PermissionError("xdg-open"), None]
    assert desktop.open_uri("https://example.org") is True
    assert popen.call_args.args[0][:2] == ["gio", "open"]


def test_no_opener_returns_false(monkeypatch, popen):
    monkeypatch.setattr(desktop.shutil, "which", lambda name: None)
    assert desktop.open_uri("https://example.org") is False
    popen.assert_not_called()


def test_link_button_is_opened_quietly_and_marked_handled(monkeypatch):
    opened = []
    monkeypatch.setattr(desktop, "open_uri", opened.append)
    button = MagicMock()
    button.get_uri.return_value = "https://www.nexusmods.com/x"
    desktop.quiet_link_button(button)
    signal, handler = button.connect.call_args.args
    assert signal == "activate-link"
    assert handler(button) is True
    assert opened == ["https://www.nexusmods.com/x"]
