"""Logging setup and diagnostics export (issues #72 and #75)."""
import json
import logging
import zipfile
from logging.handlers import RotatingFileHandler

import pytest

from lsmm.core import config, diagnostics, logsetup
from lsmm.core.installer import record_install


@pytest.fixture()
def app_dirs(tmp_path, monkeypatch, lsmm_data):
    monkeypatch.setattr(config, "APP_CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(config, "LOG_PATH", tmp_path / "state" / "lsmm.log")
    monkeypatch.setattr(config, "_STEAM_CANDIDATES", [])
    return tmp_path


@pytest.fixture()
def root_logging():
    """Restore the root logger after a test that calls setup_logging()."""
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    logsetup.RECENT.clear()
    yield root
    for h in list(root.handlers):
        if h not in handlers:
            root.removeHandler(h)
            if isinstance(h, RotatingFileHandler):
                h.close()
    root.setLevel(level)


# ── Redaction ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("raw,secret", [
    ("headers={'apikey': 'abcDEF123=='}", "abcDEF123=="),
    ('{"api_key": "s3cr3t"}', "s3cr3t"),
    ("nxm://skyrim/mods/1/files/2?key=TOKEN123&expires=170000&user_id=99", "TOKEN123"),
    ("GET https://cdn.example/f.zip?md5=HASHHASH&expires=1", "HASHHASH"),
])
def test_redact_removes_secrets(raw, secret):
    cleaned = logsetup.redact(raw)
    assert secret not in cleaned
    assert "***" in cleaned


def test_redact_leaves_normal_text():
    text = "Installed SkyUI (mod 12604) into Data/"
    assert logsetup.redact(text) == text


# ── Setup, level, rotation ───────────────────────────────────────────────────

def test_setup_creates_log_file_and_redacts(app_dirs, root_logging):
    logsetup.setup_logging()
    logging.getLogger("lsmm.test").info("request with apikey=SECRETKEY done")
    for h in root_logging.handlers:
        h.flush()
    text = config.LOG_PATH.read_text()
    assert "request with apikey=*** done" in text
    assert "SECRETKEY" not in text
    assert any("apikey=***" in line for line in logsetup.RECENT.lines())


def test_setup_twice_does_not_duplicate_handlers(app_dirs, root_logging):
    logsetup.setup_logging()
    logsetup.setup_logging()
    files = [h for h in root_logging.handlers if isinstance(h, RotatingFileHandler)]
    assert len(files) == 1
    assert root_logging.handlers.count(logsetup.RECENT) == 1


def test_log_level_saved_and_applied(app_dirs, root_logging):
    assert logsetup.get_log_level() == "DEBUG"
    logsetup.setup_logging()
    logsetup.save_log_level("warning")
    assert json.loads(config.APP_CONFIG_PATH.read_text())["log_level"] == "WARNING"
    file_handler = next(h for h in root_logging.handlers if isinstance(h, RotatingFileHandler))
    assert file_handler.level == logging.WARNING
    logging.getLogger("lsmm.test").info("hidden from file")
    file_handler.flush()
    assert "hidden from file" not in config.LOG_PATH.read_text()
    assert any("hidden from file" in line for line in logsetup.RECENT.lines())  # buffer keeps DEBUG


def test_invalid_level_rejected_and_ignored(app_dirs):
    with pytest.raises(ValueError):
        logsetup.save_log_level("CHATTY")
    config._save_app_config({"log_level": "nonsense"})
    assert logsetup.get_log_level() == "DEBUG"


def test_rotation_settings(app_dirs, root_logging):
    logsetup.setup_logging()
    fh = next(h for h in root_logging.handlers if isinstance(h, RotatingFileHandler))
    assert fh.maxBytes == 2 * 1024 * 1024
    assert fh.backupCount == 3


def test_recent_records_capacity():
    buf = logsetup.RecentRecords(capacity=3)
    log = logging.getLogger("lsmm.capacity")
    log.addHandler(buf)
    try:
        for i in range(5):
            log.warning("line %d", i)
    finally:
        log.removeHandler(buf)
    assert [ln.rsplit(" ", 1)[-1] for ln in buf.lines()] == ["2", "3", "4"]
    assert len(buf.lines(last=2)) == 2


# ── Export ───────────────────────────────────────────────────────────────────

def test_export_contains_logs_sysinfo_and_mods_without_secrets(app_dirs, root_logging, tmp_path):
    config.save_nexus_api_key("TOPSECRETKEY")
    logsetup.setup_logging()
    logging.getLogger("lsmm.test").warning("Nexus call with apikey=TOPSECRETKEY failed")
    for h in root_logging.handlers:
        h.flush()
    config.LOG_PATH.with_name("lsmm.log.1").write_text("older run\n")
    record_install("SkyUI", tmp_path / "SkyUI.zip", [], game_slug="skyrim_se",
                   nexus_meta={"mod_id": 12604})

    out = diagnostics.export_logs(tmp_path / "export/lsmm-logs", activity=["12:00 Install SkyUI ok"])
    assert out.name == "lsmm-logs.zip"
    with zipfile.ZipFile(out) as z:
        names = set(z.namelist())
        assert {"lsmm.log", "lsmm.log.1", "session.log", "sysinfo.txt",
                "installed_mods.json", "activity.txt"} <= names
        everything = "".join(z.read(n).decode() for n in names)
        sysinfo = z.read("sysinfo.txt").decode()
        mods = json.loads(z.read("installed_mods.json"))
    assert "TOPSECRETKEY" not in everything
    assert "config.json" not in names
    assert "Nexus API key set: yes" in sysinfo
    assert "LSMM version:" in sysinfo
    assert mods["games"]["skyrim_se"]["SkyUI"]["nexus"]["mod_id"] == 12604


def test_export_works_without_log_file_or_manifest(app_dirs, tmp_path):
    out = diagnostics.export_logs(tmp_path / "logs.zip")
    with zipfile.ZipFile(out) as z:
        assert "sysinfo.txt" in z.namelist()
        assert json.loads(z.read("installed_mods.json")) == {"format": 2, "games": {}, "unassigned": {}}
