"""Cancelling running downloads.

A download that can be stopped registers a CancelToken while it runs. The
GUI shows a "Cancel" button as long as any token is registered and calls
cancel_active() when it is pressed. The download checks its token between
chunks (see net.stream_to_file) and raises DownloadCancelled; download_file
then removes the partial file.

Installs are never interrupted halfway: a job unregisters its token (or
only checks it between steps) before it starts writing into the game.
"""
from __future__ import annotations

import threading


class DownloadCancelled(Exception):
    """The user cancelled the download."""

    def __init__(self, message: str = "Download cancelled"):
        super().__init__(message)


class CancelToken:
    def __init__(self, label: str = ""):
        self.label = label
        self._event = threading.Event()

    def cancel(self) -> None:
        self._event.set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def check(self) -> None:
        """Raise DownloadCancelled once cancel() was called."""
        if self._event.is_set():
            raise DownloadCancelled()

    def wait(self, seconds: float) -> bool:
        """Sleep up to ``seconds``; returns early (True) when cancelled."""
        return self._event.wait(seconds)


_LOCK = threading.Lock()
_ACTIVE: list[CancelToken] = []
# Called as listener() on the thread that changed the state.
_LISTENERS: list = []


def _notify() -> None:
    for listener in list(_LISTENERS):
        try:
            listener()
        except Exception:
            pass


def register(token: CancelToken) -> CancelToken:
    with _LOCK:
        if token not in _ACTIVE:
            _ACTIVE.append(token)
    _notify()
    return token


def unregister(token: CancelToken) -> None:
    with _LOCK:
        if token in _ACTIVE:
            _ACTIVE.remove(token)
    _notify()


def active() -> bool:
    """True while some running download can be cancelled."""
    with _LOCK:
        return any(not t.cancelled for t in _ACTIVE)


def cancel_active() -> int:
    """Cancel every registered download. Returns how many were running."""
    with _LOCK:
        tokens = [t for t in _ACTIVE if not t.cancelled]
    for token in tokens:
        token.cancel()
    _notify()
    return len(tokens)


def add_listener(listener) -> None:
    if listener not in _LISTENERS:
        _LISTENERS.append(listener)


def remove_listener(listener) -> None:
    if listener in _LISTENERS:
        _LISTENERS.remove(listener)
