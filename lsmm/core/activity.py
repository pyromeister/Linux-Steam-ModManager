"""In-memory activity log for the current session (issue #74).

Every install, uninstall, update and NXM download records an entry. The GUI
shows them newest first; failed entries carry the log lines and traceback of
the operation so the "Details" view (#73) can show them. Nothing is written
to disk (the log file already has the full history); entries survive game
switches because the log is global.
"""
from __future__ import annotations

import datetime as _dt
import threading
import traceback
from dataclasses import dataclass, field

from lsmm.core.logsetup import RECENT, redact

OK, WARNING, ERROR = "ok", "warning", "error"
MAX_ENTRIES = 200


@dataclass
class Entry:
    time: _dt.datetime
    action: str          # "Install", "Uninstall", "Update", "Download", ...
    target: str          # mod or file name
    status: str          # OK / WARNING / ERROR
    message: str = ""
    details: str = ""    # traceback + recent log lines for failures
    game: str | None = None
    id: int = field(default=0)

    def summary(self) -> str:
        game = f" [{self.game}]" if self.game else ""
        text = f"{self.time:%H:%M:%S} {self.status.upper():7} {self.action} {self.target}{game}"
        return f"{text}: {self.message}" if self.message else text


class ActivityLog:
    def __init__(self, capacity: int = MAX_ENTRIES):
        self._entries: list[Entry] = []
        self._capacity = capacity
        self._lock = threading.Lock()
        self._listeners: list = []
        self._next_id = 1

    def add(self, action: str, target: str, status: str = OK, message: str = "",
            exc: BaseException | None = None, game: str | None = None) -> Entry:
        details = ""
        if exc is not None:
            tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
            details = tb + "\n--- recent log ---\n" + "\n".join(RECENT.lines(last=40))
            if not message:
                message = str(exc) or type(exc).__name__
        with self._lock:
            entry = Entry(_dt.datetime.now(), action, target, status,
                          redact(message), redact(details), game, self._next_id)
            self._next_id += 1
            self._entries.append(entry)
            del self._entries[:-self._capacity]
            listeners = list(self._listeners)
        for listener in listeners:
            try:
                listener(entry)
            except Exception:
                pass
        return entry

    def entries(self) -> list[Entry]:
        """Newest first."""
        with self._lock:
            return list(reversed(self._entries))

    def lines(self) -> list[str]:
        return [e.summary() for e in self.entries()]

    def subscribe(self, listener) -> None:
        with self._lock:
            self._listeners.append(listener)

    def unsubscribe(self, listener) -> None:
        with self._lock:
            if listener in self._listeners:
                self._listeners.remove(listener)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


ACTIVITY = ActivityLog()
