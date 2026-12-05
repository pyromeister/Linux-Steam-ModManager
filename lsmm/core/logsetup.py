"""Logging setup shared by the CLI and the GUI.

- Rotating log file at config.LOG_PATH (2 MB, 3 backups).
- Level configurable in the app config ("log_level"), default DEBUG so a bug
  report contains everything; can be lowered in Settings.
- Secrets (Nexus API keys, NXM download keys) are redacted before anything
  is written.
- The most recent records are kept in memory (RECENT) so the GUI can show
  "Details" for a failed operation and include them in a log export.
"""
from __future__ import annotations

import collections
import logging
import re
import threading
from logging.handlers import RotatingFileHandler

from lsmm.core import config

LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")
DEFAULT_LEVEL = "DEBUG"
LOG_FORMAT = "%(asctime)s %(name)s %(levelname)s %(message)s"
MAX_BYTES = 2 * 1024 * 1024
BACKUP_COUNT = 3

_SECRET_PATTERNS = [
    # Nexus "apikey" header / JSON / query values
    re.compile(r"""(?i)(api[_-]?key["']?\s*[:=]\s*["']?)[^\s"',&}]+"""),
    # NXM link and download URL tokens
    re.compile(r"(?i)([?&](?:key|expires|user_id|md5)=)[^&\s\"']+"),
]


def redact(text: str) -> str:
    """Replace API keys and download tokens in text with ***."""
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub(r"\1***", text)
    return text


class RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


class RecentRecords(logging.Handler):
    """Keep the last ``capacity`` formatted records in memory."""

    def __init__(self, capacity: int = 1000):
        super().__init__(level=logging.DEBUG)
        self._lines: collections.deque[str] = collections.deque(maxlen=capacity)
        self._lock_lines = threading.Lock()
        self.setFormatter(RedactingFormatter(LOG_FORMAT))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            line = self.format(record)
        except Exception:  # never let logging break the app
            return
        with self._lock_lines:
            self._lines.append(line)

    def lines(self, last: int | None = None) -> list[str]:
        with self._lock_lines:
            items = list(self._lines)
        return items[-last:] if last else items

    def clear(self) -> None:
        with self._lock_lines:
            self._lines.clear()


RECENT = RecentRecords()


def get_log_level() -> str:
    level = str(config._load_app_config().get("log_level", DEFAULT_LEVEL)).upper()
    return level if level in LEVELS else DEFAULT_LEVEL


def save_log_level(level: str) -> None:
    level = level.upper()
    if level not in LEVELS:
        raise ValueError(f"Unknown log level: {level}")
    data = config._load_app_config()
    data["log_level"] = level
    config._save_app_config(data)
    apply_log_level(level)


def apply_log_level(level: str) -> None:
    """Change the file log level at runtime (the in-memory buffer keeps DEBUG)."""
    root = logging.getLogger()
    for handler in root.handlers:
        if isinstance(handler, RotatingFileHandler):
            handler.setLevel(level)


def setup_logging(level: str | None = None) -> None:
    """Configure root logging. Safe to call more than once."""
    level = (level or get_log_level()).upper()
    root = logging.getLogger()
    for handler in list(root.handlers):
        if isinstance(handler, (RotatingFileHandler, RecentRecords)):
            root.removeHandler(handler)
            if handler is not RECENT:
                handler.close()

    try:
        config.LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(config.LOG_PATH, maxBytes=MAX_BYTES, backupCount=BACKUP_COUNT)
        file_handler.setFormatter(RedactingFormatter(LOG_FORMAT))
        file_handler.setLevel(level)
        root.addHandler(file_handler)
    except OSError:
        pass  # read-only home etc.: keep the in-memory log at least

    root.addHandler(RECENT)
    root.setLevel(logging.DEBUG)
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    logging.getLogger("requests").setLevel(logging.WARNING)
