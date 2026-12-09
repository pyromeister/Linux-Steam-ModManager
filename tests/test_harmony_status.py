"""HarmonyRimWorld status in the Engine tab (#106): detection, version, one-shot latest check."""
import threading
from unittest.mock import patch

import pytest

from lsmm.engines import rimworld
from lsmm.engines.rimworld import RimWorldEngine, harmony_latest_version

HARMONY_ABOUT = """<?xml version="1.0" encoding="utf-8"?>
<ModMetaData>
  <name>Harmony</name>
  <packageId>brrainz.harmony</packageId>
  <modVersion>{version}</modVersion>
</ModMetaData>
"""


@pytest.fixture(autouse=True)
def _fresh_cache():
    rimworld.reset_harmony_latest_cache()
    yield
    rimworld.reset_harmony_latest_cache()


@pytest.fixture()
def engine(tmp_path, monkeypatch, lsmm_data) -> RimWorldEngine:
    monkeypatch.setattr(rimworld, "find_library_for_app", lambda _: tmp_path / "steam")
    return RimWorldEngine({"steam_app_id": "294100", "install_subdir": "RimWorld", "slug": "rimworld"})


def put_harmony(folder, version="2.3.3.0", package="brrainz.harmony"):
    about = folder / "About/About.xml"
    about.parent.mkdir(parents=True)
    about.write_text(HARMONY_ABOUT.format(version=version).replace("brrainz.harmony", package))


def test_not_installed(engine):
    [dep] = engine.dependency_status()
    assert dep["name"] == "Harmony" and dep["installed"] is False and dep["version"] is None
    assert dep["url"] == "https://github.com/pardeike/HarmonyRimWorld/releases/latest"


def test_detects_harmonymod_folder_and_version(engine):
    put_harmony(engine.mods_dir / "HarmonyMod", "2.3.3.0")
    [dep] = engine.dependency_status()
    assert dep["installed"] and dep["version"] == "2.3.3.0"
    assert dep["path"] == engine.mods_dir / "HarmonyMod"


def test_detects_harmony_under_other_folder_name_by_package_id(engine):
    put_harmony(engine.mods_dir / "Harmony", "2.3.6.0")
    put_harmony(engine.mods_dir / "NotHarmony", "9.9", package="someone.else")
    assert engine.find_harmony() == (engine.mods_dir / "Harmony", "2.3.6.0")


def test_detects_workshop_copy(engine):
    workshop = engine.game_root.parent.parent / "workshop/content/294100/2009463077"
    put_harmony(workshop, "v2.3.1.0")
    assert engine.find_harmony() == (workshop, "2.3.1.0")


def test_broken_about_xml_is_not_harmony(engine):
    about = engine.mods_dir / "HarmonyMod/About/About.xml"
    about.parent.mkdir(parents=True)
    about.write_text("<ModMetaData><packageId>brrainz.harmony")
    assert engine.find_harmony() is None


def test_latest_is_fetched_once_per_run_even_when_called_in_a_loop(engine):
    """A refresh loop must not hammer the GitHub API (loop protection)."""
    with patch.object(rimworld, "fetch_github_latest_tag", return_value="2.3.6.0") as fetch:
        [dep] = engine.dependency_status()
        results = {dep["latest"]() for _ in range(100)}
        results |= {harmony_latest_version() for _ in range(100)}
    assert results == {"2.3.6.0"}
    assert fetch.call_count == 1


def test_failed_lookup_is_not_retried(engine):
    with patch.object(rimworld, "fetch_github_latest_tag", return_value=None) as fetch:
        assert [harmony_latest_version() for _ in range(20)] == [None] * 20
    assert fetch.call_count == 1


def test_latest_is_fetched_once_under_concurrent_refreshes():
    calls = []
    gate = threading.Event()

    def slow_fetch(repo):
        calls.append(repo)
        gate.wait(1)
        return "2.3.6.0"

    with patch.object(rimworld, "fetch_github_latest_tag", side_effect=slow_fetch):
        threads = [threading.Thread(target=harmony_latest_version) for _ in range(10)]
        for t in threads:
            t.start()
        gate.set()
        for t in threads:
            t.join()
    assert len(calls) == 1


def test_profile_carries_harmony_config():
    import json
    from importlib.resources import files
    profile = json.loads((files("lsmm") / "games/rimworld.json").read_text())
    assert profile["harmony"]["github_repo"] == "pardeike/HarmonyRimWorld"
    assert profile["harmony"]["mods_subdir"] == "HarmonyMod"


def test_other_engines_have_no_dependencies():
    from lsmm.engines.base import BaseEngine
    from lsmm.engines.bepinex import BepInExEngine
    eng = object.__new__(BepInExEngine)
    assert eng.dependency_status() == []
    assert BaseEngine.dependency_status is BepInExEngine.dependency_status
