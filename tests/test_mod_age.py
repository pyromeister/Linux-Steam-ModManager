"""Mod dates in the mod list: release date from Nexus, else install date."""
import json
import os
import time
from unittest.mock import patch

import pytest

from lsmm.core import installer, mod_age, nexus

DAY = 86400
NOW = 1_800_000_000


def test_upload_date_wins_over_install_date():
    mod = {"name": "A", "nexus": {"uploaded_timestamp": NOW - 10 * DAY}, "installed_at": NOW}
    assert mod_age.mod_date(mod) == (NOW - 10 * DAY, mod_age.UPLOADED)
    assert mod_age.date_label(mod).startswith("released ")


def test_install_date_is_the_fallback():
    mod = {"name": "A", "nexus": {"version": "1"}, "installed_at": NOW - DAY}
    assert mod_age.mod_date(mod) == (NOW - DAY, mod_age.INSTALLED)
    assert mod_age.date_label(mod).startswith("installed ")


@pytest.mark.parametrize("bad", [None, "", "x", 0, -5])
def test_no_or_broken_date(bad):
    mod = {"name": "A", "nexus": {"uploaded_timestamp": bad}, "installed_at": bad}
    assert mod_age.mod_date(mod) == (None, "")
    assert mod_age.date_label(mod) == ""
    assert mod_age.date_tooltip(mod) == ""
    assert not mod_age.is_old(mod)


def test_old_after_two_years():
    young = {"name": "Y", "nexus": {"uploaded_timestamp": NOW - 700 * DAY}}
    old = {"name": "O", "nexus": {"uploaded_timestamp": NOW - 800 * DAY}}
    assert not mod_age.is_old(young, NOW)
    assert mod_age.is_old(old, NOW)
    assert "common cause" in mod_age.date_tooltip(old, NOW)
    assert "common cause" not in mod_age.date_tooltip(young, NOW)


def test_age_text():
    assert mod_age.age_text(NOW, NOW) == "today"
    assert mod_age.age_text(NOW - DAY, NOW) == "1 day"
    assert mod_age.age_text(NOW - 5 * DAY, NOW) == "5 days"
    assert mod_age.age_text(NOW - 100 * DAY, NOW) == "3 months"
    assert mod_age.age_text(NOW - 3 * 365 * DAY, NOW) == "3 years"


def test_sort_oldest_and_newest_first_undated_last():
    mods = [
        {"name": "b", "nexus": {"uploaded_timestamp": NOW - 5 * DAY}},
        {"name": "none"},
        {"name": "a", "installed_at": NOW - 50 * DAY},
        {"name": "c", "nexus": {"uploaded_timestamp": NOW}},
    ]
    oldest = [m["name"] for m in sorted(mods, key=mod_age.sort_key)]
    newest = [m["name"] for m in sorted(mods, key=lambda m: mod_age.sort_key(m, newest_first=True))]
    assert oldest == ["a", "b", "c", "none"]
    assert newest == ["c", "b", "a", "none"]


def test_add_install_dates_from_manifest_and_legacy_archive(tmp_path):
    archive = tmp_path / "old.7z"
    archive.write_bytes(b"x")
    os.utime(archive, (NOW - 900 * DAY, NOW - 900 * DAY))
    manifest = {
        "New": {"installed_at": NOW},
        "Legacy": {"archive": str(archive), "files": []},
        "Gone": {"archive": str(tmp_path / "missing.zip"), "files": []},
    }
    mods = [{"name": "New"}, {"name": "Legacy"}, {"name": "Gone"}, {"name": "Unmanaged"}]
    mod_age.add_install_dates(mods, manifest)
    assert mods[0]["installed_at"] == NOW
    assert mods[1]["installed_at"] == NOW - 900 * DAY
    assert "installed_at" not in mods[2]
    assert "installed_at" not in mods[3]


# ── Where the dates come from ──────────────────────────────────────────────

def test_record_install_stores_install_time(tmp_path, monkeypatch):
    monkeypatch.setattr(installer, "MANIFEST_PATH", tmp_path / "installed_mods.json")
    before = int(time.time())
    installer.record_install("A", tmp_path / "a.zip", [], game_slug="g")
    entry = installer.load_manifest("g")["A"]
    assert before <= entry["installed_at"] <= int(time.time())


def test_set_uploaded_timestamps_writes_once_and_only_nexus_mods(tmp_path, monkeypatch):
    monkeypatch.setattr(installer, "MANIFEST_PATH", tmp_path / "installed_mods.json")
    installer.save_manifest({
        "A": {"game": "g", "nexus": {"mod_id": 1, "file_id": 2}},
        "B": {"game": "g"},
    }, "g")
    saves = []
    real_save = installer.save_manifest
    monkeypatch.setattr(installer, "save_manifest", lambda m, s: (saves.append(1), real_save(m, s)))
    assert installer.set_uploaded_timestamps("g", {"A": NOW, "B": NOW, "Missing": NOW}) == 1
    assert len(saves) == 1
    manifest = installer.load_manifest("g")
    assert manifest["A"]["nexus"]["uploaded_timestamp"] == NOW
    assert "nexus" not in manifest["B"]
    # Same value again: nothing to write
    assert installer.set_uploaded_timestamps("g", {"A": NOW}) == 0
    assert len(saves) == 1


def _files_json(files, updates=None):
    return json.dumps({"files": files, "file_updates": updates or []}).encode()


def test_check_update_reports_installed_upload_time_from_the_same_request():
    files = [
        {"file_id": 10, "name": "Main", "category_name": "MAIN", "uploaded_timestamp": NOW - 900 * DAY},
        {"file_id": 11, "name": "Main", "category_name": "MAIN", "uploaded_timestamp": NOW},
    ]
    info = {}
    with patch.object(nexus.net, "request", return_value=_files_json(files)) as req:
        latest = nexus.check_update("dom", 1, 10, "key", installed_info=info)
    assert req.call_count == 1  # the date costs no extra request
    assert latest["file_id"] == 11
    assert info == {"uploaded_timestamp": NOW - 900 * DAY}


def test_check_update_without_known_file_leaves_info_empty():
    info = {}
    with patch.object(nexus.net, "request", return_value=_files_json([])):
        nexus.check_update("dom", 1, 10, "key", installed_info=info)
    assert info == {}


def test_md5_match_carries_upload_time():
    answer = [{"mod": {"mod_id": 5, "name": "X"},
               "file_details": {"file_id": 7, "version": "1", "uploaded_timestamp": NOW}}]
    with patch.object(nexus.net, "request", return_value=json.dumps(answer).encode()):
        hit = nexus.search_by_md5("dom", "abc", "key")
    assert hit["uploaded_timestamp"] == NOW
