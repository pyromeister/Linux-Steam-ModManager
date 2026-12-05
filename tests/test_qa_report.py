"""Release QA report (issue #98): no real Steam, no changes, no secrets."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from lsmm import cli
from lsmm.core import config, qa_report, utils
from lsmm.core.installer import record_install


@pytest.fixture()
def fake_steam(tmp_path, monkeypatch, lsmm_data):
    root = tmp_path / "Steam"
    sd = Path("/run/media/deck/sd")
    monkeypatch.setattr(config, "APP_CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(config, "get_steam_root", lambda: root)
    monkeypatch.setattr(config, "get_all_library_paths", lambda _root=None: [root, sd])
    monkeypatch.setattr(config, "find_library_for_app",
                        lambda app_id: sd if str(app_id) == "1091500" else None)
    engine = SimpleNamespace(
        paths=SimpleNamespace(verify=lambda: [f"Game not found: {tmp_path}/x"]),
        has_framework_setup=True, framework_name="RED4ext",
        is_framework_installed=lambda: False,
    )
    monkeypatch.setattr(utils, "load_engine", lambda slug: engine)
    config.save_nexus_api_key("SECRETKEY123")
    record_install("SomeMod", tmp_path / "m.zip", [], game_slug="cyberpunk_2077")
    return tmp_path


def test_collect_reports_games_libraries_and_framework(fake_steam):
    report = qa_report.collect()
    games = {g["slug"]: g for g in report["games"]}
    cp = games["cyberpunk_2077"]
    assert cp["installed"] is True and cp["on_microsd"] is True
    assert cp["framework"] == {"name": "RED4ext", "installed": False}
    assert cp["mods_tracked"] == 1
    assert games["starfield"]["installed"] is False
    assert [lib["on_microsd"] for lib in report["steam"]["libraries"]] == [False, True]
    assert report["nexus_api_key_set"] is True
    assert report["temp_dir_writable"] is True
    assert set(report["tools"]) == set(qa_report.TOOLS)


def test_report_has_no_secrets_and_short_home_paths(fake_steam, monkeypatch):
    monkeypatch.setenv("HOME", str(fake_steam))
    text = qa_report.write_report(None, "json") + qa_report.write_report(None, "md")
    assert "SECRETKEY123" not in text
    assert str(fake_steam) not in text


def test_markdown_lists_games_and_points_to_checklists(fake_steam):
    text = qa_report.render_markdown(qa_report.collect())
    assert "| Cyberpunk 2077 | red4 | yes | RED4ext: no | 1 |" in text
    assert "microSD" in text
    assert "#55" in text and "#56" in text


def test_broken_profile_does_not_stop_the_report(fake_steam, monkeypatch):
    def boom(slug):
        raise RuntimeError("engine exploded")
    monkeypatch.setattr(utils, "load_engine", boom)
    games = {g["slug"]: g for g in qa_report.collect()["games"]}
    assert games["cyberpunk_2077"]["error"] == "engine exploded"


def test_steam_deck_detection(monkeypatch):
    values = {"/sys/class/dmi/id/board_vendor": "Valve", "/sys/class/dmi/id/board_name": "Galileo"}
    monkeypatch.setattr(qa_report, "_read", lambda path: values.get(path, ""))
    assert qa_report.steam_deck_model() == "Steam Deck OLED"
    values.clear()
    assert qa_report.steam_deck_model() is None


def test_cli_writes_json_by_extension(fake_steam, capsys):
    out = fake_steam / "qa.json"
    assert cli.main(["qa-report", "--output", str(out)]) == 0
    assert json.loads(out.read_text())["lsmm"]["version"]
    assert "QA report written" in capsys.readouterr().out
