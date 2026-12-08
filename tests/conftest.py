import os
import tempfile
from pathlib import Path

# Point HOME at a throwaway directory *before* lsmm is imported. lsmm computes
# its config/data/staging paths from Path.home() at import time, so this keeps
# every test away from the real user's mods, manifest and Steam config.
_TEST_HOME = tempfile.mkdtemp(prefix="lsmm-test-home-")
os.environ["HOME"] = _TEST_HOME

import socket  # noqa: E402

import pytest  # noqa: E402

from lsmm.core import installer, staging  # noqa: E402


class NetworkAccessBlocked(RuntimeError):
    """A test tried to reach the network without @pytest.mark.network.

    Deliberately not an OSError, so code under test that catches network
    errors cannot swallow it and the test fails loudly.
    """


@pytest.fixture(autouse=True)
def block_network(request, monkeypatch):
    """Fail any test that opens an internet connection unless marked ``network``.

    Unix domain sockets (D-Bus, X11 for the GUI tests) stay allowed.
    """
    if request.node.get_closest_marker("network"):
        yield
        return

    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex

    def _blocked(what):
        raise NetworkAccessBlocked(
            f"{request.node.nodeid} tried to access the network ({what}); "
            "mock it or mark the test with @pytest.mark.network"
        )

    def guarded_connect(sock, address):
        if sock.family == socket.AF_UNIX:
            return real_connect(sock, address)
        _blocked(address)

    def guarded_connect_ex(sock, address):
        if sock.family == socket.AF_UNIX:
            return real_connect_ex(sock, address)
        _blocked(address)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", guarded_connect_ex)
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *a, **k: _blocked(host))
    yield


@pytest.fixture(autouse=True)
def reset_migration_flag():
    """Reset the module-level migration guard between tests."""
    installer._migration_done = False
    yield
    installer._migration_done = False


@pytest.fixture()
def fake_manifest_path(tmp_path, monkeypatch):
    """Point MANIFEST_PATH to a temp file so tests never touch the real user path."""
    path = tmp_path / "installed_mods.json"
    monkeypatch.setattr(installer, "MANIFEST_PATH", path)
    return path


@pytest.fixture()
def lsmm_data(tmp_path, monkeypatch) -> Path:
    """Redirect manifest, archive cache, backups and staging into tmp_path.

    Returns the data root. Use it for engine tests that install or uninstall.
    """
    root = tmp_path / "lsmm-data"
    monkeypatch.setattr(installer, "MANIFEST_PATH", root / "installed_mods.json")
    monkeypatch.setattr(installer, "ARCHIVES_DIR", root / "archives")
    monkeypatch.setattr(installer, "BACKUPS_DIR", root / "backups")
    monkeypatch.setattr(staging, "STAGING_ROOT", root / "staging")
    return root


@pytest.fixture(autouse=True)
def reset_activity():
    """Each test starts with an empty session activity log (#74)."""
    from lsmm.core.activity import ACTIVITY
    ACTIVITY.clear()
    yield
    ACTIVITY.clear()


@pytest.fixture(autouse=True)
def no_game_art_downloads(monkeypatch):
    """Keep GUI tests from starting Steam art downloads (#156).

    Tests of the downloader itself raise the budget again.
    """
    from lsmm.core import steam_art
    steam_art.reset_for_tests()
    monkeypatch.setattr(steam_art, "MAX_DOWNLOADS_PER_RUN", 0)
    yield
    steam_art.reset_for_tests()
