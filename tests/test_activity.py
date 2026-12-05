"""Session activity log tests (issue #74)."""
import logging

from lsmm.core.activity import ACTIVITY, ERROR, OK, WARNING, ActivityLog
from lsmm.core.logsetup import RECENT


def test_entries_are_newest_first_and_capped():
    log = ActivityLog(capacity=3)
    for i in range(5):
        log.add("Install", f"mod{i}")
    assert [e.target for e in log.entries()] == ["mod4", "mod3", "mod2"]
    assert [e.id for e in log.entries()] == [5, 4, 3]


def test_failure_captures_traceback_and_recent_log_lines():
    log = ActivityLog()
    RECENT.clear()
    logging.getLogger("lsmm.test").error("extracting broke here")
    try:
        raise RuntimeError("disk full")
    except RuntimeError as e:
        entry = log.add("Install", "Big Mod.7z", ERROR, exc=e, game="skyrimse")
    assert entry.message == "disk full"
    assert "Traceback" in entry.details and "RuntimeError: disk full" in entry.details
    assert "--- recent log ---" in entry.details
    assert entry.summary().endswith("Install Big Mod.7z [skyrimse]: disk full")
    assert "ERROR" in entry.summary()


def test_messages_and_details_are_redacted():
    log = ActivityLog()
    try:
        raise ValueError("bad response for apikey=SECRET123 at /home/tony/mods")
    except ValueError as e:
        entry = log.add("Download", "x", ERROR, exc=e)
    assert "SECRET123" not in entry.message
    assert "SECRET123" not in entry.details


def test_listeners_get_entries_and_broken_listener_is_ignored():
    log = ActivityLog()
    seen = []

    def boom(_entry):
        raise RuntimeError("listener bug")

    log.subscribe(boom)
    log.subscribe(seen.append)
    entry = log.add("Uninstall", "Old Mod", WARNING, "nothing to remove")
    assert seen == [entry]
    log.unsubscribe(seen.append)
    log.unsubscribe(seen.append)  # unknown listener: no error
    log.add("Uninstall", "Other")
    assert len(seen) == 1


def test_lines_and_clear():
    ACTIVITY.add("Install", "A", OK)
    ACTIVITY.add("Install", "B", WARNING, "skipped")
    lines = ACTIVITY.lines()
    assert len(lines) == 2 and "B" in lines[0] and "skipped" in lines[0]
    ACTIVITY.clear()
    assert ACTIVITY.entries() == []
