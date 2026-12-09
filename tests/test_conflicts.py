"""File conflict hints for the mod list (#154)."""
from lsmm.core.conflicts import conflict_text, conflict_tooltip, file_conflicts, winner
from lsmm.engines.base import BaseEngine


def _manifest():
    return {
        "ArchiveXL": {"game": "cp", "files": ["/g/r6/a.xl", "/g/r6/shared.reds"], "installed_at": 100},
        "Patch": {"game": "cp", "files": ["/g/r6/shared.reds.disabled", "/g/r6/p.reds"], "installed_at": 200},
        "Alone": {"game": "cp", "files": ["/g/r6/alone.reds"]},
        "Other game": {"game": "sk", "files": ["/g/r6/shared.reds"]},
    }


def test_shared_files_are_conflicts_of_both_mods_only_within_the_game():
    result = file_conflicts(_manifest(), "cp")
    assert result == {
        "ArchiveXL": {"Patch": ["/g/r6/shared.reds"]},
        "Patch": {"ArchiveXL": ["/g/r6/shared.reds"]},
    }


def test_no_conflicts_without_shared_files():
    assert file_conflicts({"A": {"files": ["/a"]}, "B": {"files": ["/b"]}}, "cp") == {}
    assert file_conflicts({"A": "broken", "B": {"files": None}}, "cp") == {}


def test_the_later_install_overwrites_the_earlier_one():
    m = _manifest()
    assert winner(m, "ArchiveXL", "Patch") == "Patch"
    others = file_conflicts(m, "cp")
    assert conflict_text("Patch", others["Patch"], m) == "Overwrites 1 file of ArchiveXL"
    assert conflict_text("ArchiveXL", others["ArchiveXL"], m) == "1 file overwritten by Patch"


def test_unknown_order_and_several_mods_say_shares():
    m = {"A": {"files": ["/x", "/y"]}, "B": {"files": ["/x", "/y"]}, "C": {"files": ["/x"]}}
    others = file_conflicts(m, None)
    assert conflict_text("B", {"A": others["B"]["A"]}, m) == "Shares 2 files with A"
    assert conflict_text("A", others["A"], m) == "Shares 3 files with 2 mods"
    assert conflict_text("A", {}, m) == ""


def test_tooltip_lists_file_names_and_cuts_long_lists():
    tip = conflict_tooltip({"B": [f"/d/f{i}.reds" for i in range(10)]}, limit=3)
    assert tip.splitlines() == ["B:", "  f0.reds", "  f1.reds", "  f2.reds", "  … and 7 more"]


def test_engine_default_reads_the_manifest(monkeypatch):
    class Engine(BaseEngine):
        install = uninstall = list_mods = None

    monkeypatch.setattr("lsmm.core.installer.load_manifest", lambda slug: _manifest())
    result = Engine({"slug": "cp"}).mod_conflicts()
    assert set(result) == {"ArchiveXL", "Patch"}
