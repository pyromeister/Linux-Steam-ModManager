"""Cancelling running downloads (no GTK, no network)."""
import io
from unittest.mock import MagicMock, patch

import pytest

from lsmm.core import cancel, net, nexus
from lsmm.core.activity import ACTIVITY, WARNING
from lsmm.gui.handlers import nxm as handler

URL = "nxm://stardewvalley/mods/{mod}/files/{file}?key=abc&expires=9999999999&user_id=42"


class FakeResponse:
    """A body that arrives in chunks; calls on_read after each chunk."""

    def __init__(self, chunks: int, on_read=None):
        self._left = chunks
        self._on_read = on_read
        self.headers = {"Content-Length": str(chunks * 4)}
        self.reads = 0

    def read(self, n=-1):
        if self._left == 0:
            return b""
        self._left -= 1
        self.reads += 1
        if self._on_read:
            self._on_read(self.reads)
        return b"data"

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class SyncThread:
    def __init__(self, target=None, args=(), kwargs=None, daemon=None):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)


@pytest.fixture(autouse=True)
def clean_registry():
    yield
    with cancel._LOCK:
        cancel._ACTIVE.clear()
    cancel._LISTENERS.clear()


# ── Core ─────────────────────────────────────────────────────────────────────

def test_token_check_raises_only_after_cancel():
    token = cancel.CancelToken()
    token.check()
    token.cancel()
    assert token.cancelled
    with pytest.raises(cancel.DownloadCancelled):
        token.check()


def test_registry_reports_active_and_cancels_all():
    seen = []
    cancel.add_listener(lambda: seen.append(cancel.active()))
    a = cancel.register(cancel.CancelToken("a"))
    b = cancel.register(cancel.CancelToken("b"))
    assert cancel.active()
    assert cancel.cancel_active() == 2
    assert a.cancelled and b.cancelled
    assert not cancel.active()
    cancel.unregister(a)
    cancel.unregister(b)
    assert seen  # listeners hear every change
    assert cancel.cancel_active() == 0


def test_stream_stops_between_chunks_when_cancelled():
    token = cancel.CancelToken()
    resp = FakeResponse(10, on_read=lambda n: token.cancel() if n == 3 else None)
    out = io.BytesIO()
    with pytest.raises(cancel.DownloadCancelled):
        net.stream_to_file(resp, out, max_bytes=10_000, cancel=token)
    assert resp.reads == 3
    assert out.getvalue() == b"data" * 3


def test_download_file_cancel_removes_partial_file(tmp_path):
    token = cancel.CancelToken()
    resp = FakeResponse(10, on_read=lambda n: token.cancel() if n == 2 else None)
    dest = tmp_path / "mod.zip"
    with patch.object(net, "urlopen", return_value=resp):
        with pytest.raises(cancel.DownloadCancelled):
            nexus.download_file("https://cdn.example/mod.zip", dest, cancel=token)
    assert not dest.exists()


# ── NXM queue ────────────────────────────────────────────────────────────────

@pytest.fixture()
def glib(monkeypatch):
    g = MagicMock()
    g.idle_add.side_effect = lambda fn, *a: fn(*a)
    monkeypatch.setattr(handler, "_glib", lambda: g)
    return g


@pytest.fixture()
def env(monkeypatch, tmp_path, glib):
    monkeypatch.setattr(handler, "ARCHIVES_DIR", tmp_path / "archives")
    monkeypatch.setattr(handler, "ensure_archive_suffix", lambda p: p)
    monkeypatch.setattr(handler.threading, "Thread", SyncThread)
    monkeypatch.setattr(nexus, "get_download_link",
                        lambda n, k: f"https://cdn.example/mod-{n['mod_id']}.zip")
    monkeypatch.setattr(nexus, "get_mod_files", lambda d, m, k: [])
    win = MagicMock()
    win._game_slug = "stardew_valley"
    yield win, tmp_path / "archives" / "stardew_valley"
    handler.clear_queue()
    handler._LISTENERS.clear()


def _installed(win):
    return [c.kwargs["nexus_meta"]["mod_id"] for c in win.engine.install.call_args_list]


def test_cancel_stops_running_download_and_queue_goes_on(env, monkeypatch):
    win, archives = env
    seen_tokens = []

    def download_file(url, dest, on_progress=None, expected_md5=None, cancel=None):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"partial")
        seen_tokens.append(cancel)
        if "mod-1" in url:
            # The user presses Cancel while mod 1 downloads; mod 2 is waiting.
            handler.enqueue(win, {"game_domain": "stardewvalley", "mod_id": 2, "file_id": 20},
                            "key", quiet=True)
            assert handler.cancel_current() is True
            dest.unlink()  # download_file removes the partial file itself
            cancel.check()

    monkeypatch.setattr(nexus, "download_file", download_file)
    results = []
    handler.add_listener(lambda w, n, ok: results.append((n["mod_id"], ok)))
    handler.do_nxm_import(win, URL.format(mod=1, file=10), "key")

    assert results == [(1, False), (2, True)]
    assert _installed(win) == [2]
    assert not (archives / "mod-1.zip").exists()
    assert all(t is not None for t in seen_tokens)
    entry = next(e for e in ACTIVITY.entries() if e.target == "mod-1.zip")
    assert entry.status == WARNING and entry.message == "Cancelled"
    toasts = [c.args[0] for c in win._toast.call_args_list]
    assert "Download cancelled — 1 more waiting" in toasts
    assert not cancel.active()
    assert handler._running is False


def test_cancel_after_download_deletes_archive_and_skips_install(env, monkeypatch):
    win, archives = env

    def download_file(url, dest, on_progress=None, expected_md5=None, cancel=None):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"complete")
        cancel.cancel()  # pressed right as the last chunk arrived

    monkeypatch.setattr(nexus, "download_file", download_file)
    handler.do_nxm_import(win, URL.format(mod=1, file=10), "key")
    win.engine.install.assert_not_called()
    assert not (archives / "mod-1.zip").exists()


def test_cancel_during_rate_limit_wait(env, monkeypatch):
    win, _ = env
    link = MagicMock(side_effect=nexus.NexusRateLimitError(60))
    monkeypatch.setattr(nexus, "get_download_link", link)
    monkeypatch.setattr(handler, "_sleep", lambda s: handler.cancel_current())
    handler.do_nxm_import(win, URL.format(mod=1, file=10), "key")
    assert link.call_count == 1  # no retry after the cancel
    win.engine.install.assert_not_called()
    win._toast_details.assert_not_called()  # a cancel is not an error


def test_install_is_not_cancellable(env, monkeypatch):
    """Once the archive is complete the token is gone: Cancel cannot cut an install."""
    win, _ = env

    def download_file(url, dest, on_progress=None, expected_md5=None, cancel=None):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"ok")

    def install(*a, **k):
        assert not cancel.active()
        assert handler.cancel_current() is False

    monkeypatch.setattr(nexus, "download_file", download_file)
    win.engine.install.side_effect = install
    monkeypatch.setattr("lsmm.gui.handlers.install.install_with_choices",
                        lambda w, e, dest, kw: e.install(dest, **kw))
    handler.do_nxm_import(win, URL.format(mod=1, file=10), "key")
    assert _installed(win) == [1]


def test_cancel_all_clears_queue_and_running():
    with handler._LOCK:
        handler._QUEUE.extend([(None, {}, "k", None), (None, {}, "k", None)])
    token = cancel.register(cancel.CancelToken())
    assert handler.cancel_all() == (True, 2)
    assert token.cancelled
    assert handler.pending() == 0
