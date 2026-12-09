"""Fast game switching: manifest cache, quick active check, tooltip cap."""
import json
import os

from lsmm.core import installer
from lsmm.core.conflicts import conflict_tooltip
from lsmm.core.installer import load_manifest, load_raw_manifest, save_manifest
from lsmm.engines import red4
from tests.test_red4 import engine, make_zip  # noqa: F401 - fixture


def test_manifest_is_parsed_once_and_returned_as_a_copy(lsmm_data, monkeypatch):
    save_manifest({"A": {"game": "g", "files": ["/x/a"]}}, "g")
    calls = []
    real = installer._resolve_manifest_paths
    monkeypatch.setattr(installer, "_resolve_manifest_paths",
                        lambda m, cache=None: calls.append(1) or real(m, cache))
    first = load_manifest("g")
    first["A"]["files"].append("/changed")
    first["B"] = {}
    second = load_manifest("g")
    assert second == {"A": {"game": "g", "files": ["/x/a"]}}
    assert calls == []  # save_manifest filled the cache


def test_manifest_cache_follows_writes_and_outside_changes(lsmm_data):
    save_manifest({"A": {"game": "g", "files": []}}, "g")
    assert set(load_manifest("g")) == {"A"}
    save_manifest({"A": {"game": "g", "files": []}, "B": {"game": "g", "files": []}}, "g")
    assert set(load_manifest("g")) == {"A", "B"}

    # Another process (the CLI) replaces the file
    raw = json.loads(installer.MANIFEST_PATH.read_text())
    raw["games"]["g"]["C"] = {"game": "g", "files": []}
    tmp = installer.MANIFEST_PATH.with_name("other.tmp")
    tmp.write_text(json.dumps(raw))
    os.replace(tmp, installer.MANIFEST_PATH)
    assert set(load_manifest("g")) == {"A", "B", "C"}

    installer.MANIFEST_PATH.unlink()
    assert load_raw_manifest()["games"] == {}


def test_manifest_paths_resolve_folders_once(lsmm_data, tmp_path):
    real = tmp_path / "real"
    (real / "sub").mkdir(parents=True)
    link = tmp_path / "link"
    link.symlink_to(real)
    files = [str(link / "sub" / f"f{i}") for i in range(3)] + [str(link / "sub" / "x" / ".." / "y")]
    installer.MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
    installer.MANIFEST_PATH.write_text(json.dumps(
        {"format": 2, "games": {"g": {"A": {"game": "g", "files": files}}}, "unassigned": {}}))
    got = load_manifest("g")["A"]["files"]
    assert got[:3] == [str(real / "sub" / f"f{i}") for i in range(3)]
    assert got[3] == str(real / "sub" / "y")


def test_active_check_fast_path_matches_full_check(engine, tmp_path):  # noqa: F811
    archive = make_zip(tmp_path / "m.zip", {"a.archive": "a", "b.archive": "b"})
    engine.install(archive, mod_name="M")
    assert engine.list_mods()[0]["active"] is True  # hard links

    deployed = engine.game_root / "archive/pc/mod/a.archive"
    staged = red4.get_mod_staging_dir("cyberpunk_2077", "M").resolve() / "archive/pc/mod/a.archive"
    deployed.unlink()
    deployed.symlink_to(staged)
    assert engine.list_mods()[0]["active"] is True  # symlink to own staging

    deployed.unlink()
    deployed.write_text("a")  # a copy with the same bytes still counts
    assert engine.list_mods()[0]["active"] is True

    deployed.write_text("changed")
    assert engine.list_mods()[0]["active"] is False
    deployed.unlink()
    assert engine.list_mods()[0]["active"] is False


def test_plainly_deployed_is_never_true_for_foreign_files(tmp_path):
    staged = tmp_path / "staged"
    staged.write_text("x")
    other = tmp_path / "other"
    other.write_text("x")
    dest = tmp_path / "dest"
    dest.symlink_to(other)
    assert not red4._plainly_deployed(str(dest), str(staged))
    assert not red4._plainly_deployed(str(tmp_path / "missing"), str(staged))
    dest.unlink()
    os.link(staged, dest)
    assert red4._plainly_deployed(str(dest), str(staged))


def test_conflict_tooltip_caps_the_number_of_mods():
    others = {f"Mod {i:02d}": ["a/x.archive"] for i in range(25)}
    text = conflict_tooltip(others)
    assert "Mod 09:" in text and "Mod 10:" not in text
    assert text.endswith("… and 15 more mods")
    assert "more mods" not in conflict_tooltip({"One": ["f"]})
