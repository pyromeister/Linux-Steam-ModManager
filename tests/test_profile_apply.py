"""Loading profiles and switching many mods at once without slowing down."""

import os
from unittest.mock import MagicMock, patch

import pytest

from lsmm.core import profiles as prof
from lsmm.core.installer import ConflictError
from lsmm.engines.base import BaseEngine
from tests.test_red4 import engine, make_zip  # noqa: F401  (fixture)


@pytest.fixture(autouse=True)
def profiles_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(prof, "PROFILES_DIR", tmp_path / "profiles")


MODS = [
    {"name": "A", "active": True, "kind": "mod"},
    {"name": "B", "active": False, "kind": "mod"},
    {"name": "Fw", "active": True, "kind": "framework"},
    {"name": "Plug", "active": False, "kind": "se_plugin"},
]


def test_target_states_only_lists_mods_that_change():
    assert prof.target_states(MODS, "Vanilla") == {"A": False}
    assert prof.target_states(MODS, "All Mods") == {"B": True, "Plug": True}
    assert prof.target_states(MODS, "P", {"active_mods": ["B"]}) == {"A": False, "B": True}
    assert prof.target_states(MODS, "P", {"active_mods": ["A"]}) == {}


def test_apply_profile_uses_one_batch_and_sets_load_order():
    prof.save("g", "P", ["B"], ["B.esp"])
    eng = MagicMock(has_load_order=True)
    eng.list_mods.return_value = MODS
    eng.apply_mod_states.return_value = {}
    result = prof.apply(eng, "g", "P", on_progress=print)
    eng.apply_mod_states.assert_called_once_with({"A": False, "B": True}, on_progress=print)
    eng.set_load_order.assert_called_once_with(["B.esp"])
    assert result == {"changed": ["A", "B"], "failed": {}}
    assert prof.get_active("g") == "P"


def test_apply_profile_without_changes_touches_nothing():
    eng = MagicMock(has_load_order=False)
    eng.list_mods.return_value = [{"name": "A", "active": True, "kind": "mod"}]
    assert prof.apply(eng, "g", "All Mods") == {"changed": [], "failed": {}}
    eng.apply_mod_states.assert_not_called()


def test_apply_missing_profile_raises():
    with pytest.raises(ValueError, match="Profile not found"):
        prof.apply(MagicMock(), "g", "Nope")


class ToyEngine(BaseEngine):
    has_activation_toggle = True

    def __init__(self):
        super().__init__({"slug": "toy"})
        self.calls = []

    def install(self, *a, **k):
        pass

    def uninstall(self, name):
        pass

    def list_mods(self):
        return []

    def set_mods_active(self, names, active, on_progress=None):
        self.calls.append((list(names), active))
        for done in range(1, len(names) + 1):
            if on_progress:
                on_progress(done, len(names))
        return {"bad": ValueError("x")} if "bad" in names else {}


def test_base_apply_mod_states_disables_first_and_counts_progress():
    toy = ToyEngine()
    progress = []
    failed = toy.apply_mod_states(
        {"on1": True, "off1": False, "bad": True, "off2": False},
        on_progress=lambda d, t: progress.append((d, t)),
    )
    assert toy.calls == [(["off1", "off2"], False), (["on1", "bad"], True)]
    assert progress == [(1, 4), (2, 4), (3, 4), (4, 4)]
    assert list(failed) == ["bad"]


# ── RED4: one conflict index per batch ────────────────────────────────────────

def install_many(engine, tmp_path, count):  # noqa: F811
    for i in range(count):
        files = {f"Mod{i}.archive": "x", f"r6/scripts/Mod{i}/a.reds": "y"}
        engine.install(make_zip(tmp_path / f"Mod{i}.zip", files), mod_name=f"Mod{i}")


def test_red4_enable_all_builds_the_conflict_index_once(engine, tmp_path):  # noqa: F811
    install_many(engine, tmp_path, 6)
    assert engine.set_mods_active([f"Mod{i}" for i in range(6)], False) == {}
    with patch.object(engine, "_claims_index", wraps=engine._claims_index) as build:
        failures = engine.set_mods_active([f"Mod{i}" for i in range(6)], True)
    assert failures == {}
    assert build.call_count == 1
    assert all(m["active"] for m in engine.list_mods())


def test_red4_disable_only_batch_needs_no_conflict_index(engine, tmp_path):  # noqa: F811
    install_many(engine, tmp_path, 3)
    with patch.object(engine, "_claims_index") as build:
        assert engine.set_mods_active(["Mod0", "Mod1", "Mod2"], False) == {}
    build.assert_not_called()
    assert not any(m["active"] for m in engine.list_mods())


def _conflict_lists(failures):
    return {name: sorted(error.conflicts) for name, error in failures.items()}


def test_red4_batch_reports_the_same_conflicts_as_mod_by_mod(engine, tmp_path):  # noqa: F811
    from lsmm.core.staging import get_mod_staging_dir
    install_many(engine, tmp_path, 4)
    engine.set_mods_active([f"Mod{i}" for i in range(4)], False)
    for owner in ("Mod1", "Mod2"):  # two staged mods ship the same file
        shared = get_mod_staging_dir("cyberpunk_2077", owner) / "r6/scripts/shared.reds"
        shared.write_text(owner)
    names = [f"Mod{i}" for i in range(4)]

    one_by_one = {}
    for name in names:
        try:
            engine.enable_mod(name)
        except ConflictError as error:
            one_by_one[name] = error
    engine.set_mods_active(names, False)
    batch = engine.set_mods_active(names, True)

    assert set(batch) == {"Mod1", "Mod2"}
    assert _conflict_lists(batch) == _conflict_lists(one_by_one)
    states = {m["name"]: m["active"] for m in engine.list_mods()}
    assert states == {"Mod0": True, "Mod1": False, "Mod2": False, "Mod3": True}


def test_red4_profile_swap_disables_before_enabling(engine, tmp_path):  # noqa: F811
    install_many(engine, tmp_path, 3)
    engine.set_mods_active(["Mod2"], False)
    assert engine.apply_mod_states({"Mod2": True, "Mod0": False, "Mod1": False}) == {}
    states = {m["name"]: m["active"] for m in engine.list_mods()}
    assert states == {"Mod0": False, "Mod1": False, "Mod2": True}


def test_red4_enabling_an_active_mod_does_not_redeploy(engine, tmp_path):  # noqa: F811
    install_many(engine, tmp_path, 1)
    with patch("lsmm.engines.red4.deploy_mod") as deploy:
        assert engine.set_mods_active(["Mod0"], True) == {}
    deploy.assert_not_called()


def test_red4_redmods_compile_once_per_profile_load(engine, tmp_path):  # noqa: F811
    for name in ("RedA", "RedB"):
        archive = make_zip(tmp_path / f"{name}.zip", {f"mods/{name}/info.json": "{}"})
        with patch.object(engine, "compile_redmods"):
            engine.install(archive, mod_name=name)
    with patch.object(engine, "compile_redmods"):
        engine.set_mods_active(["RedB"], False)
    with patch.object(engine, "compile_redmods") as compile_redmods:
        assert engine.apply_mod_states({"RedA": False, "RedB": True}) == {}
    compile_redmods.assert_called_once_with()


def test_red4_progress_is_reported_per_mod(engine, tmp_path):  # noqa: F811
    install_many(engine, tmp_path, 3)
    engine.set_mods_active(["Mod0", "Mod1", "Mod2"], False)
    progress = []
    engine.set_mods_active(["Mod0", "Mod1", "Mod2"], True, on_progress=lambda d, t: progress.append(d))
    assert progress == [1, 2, 3]


def test_staged_tree_with_symlink_still_deploys_and_undeploys(engine, tmp_path):  # noqa: F811
    from lsmm.core.staging import deploy_mod, get_mod_staging_dir, undeploy_mod
    install_many(engine, tmp_path, 1)
    staging = get_mod_staging_dir("cyberpunk_2077", "Mod0")
    real = staging / "archive/pc/mod/real.archive"
    real.write_text("r")
    os.symlink(real, staging / "archive/pc/mod/alias.archive")
    deploy_mod("cyberpunk_2077", "Mod0", engine.game_root)
    alias = engine.game_root / "archive/pc/mod/alias.archive"
    assert alias.read_text() == "r" and os.path.samefile(alias, real)
    undeploy_mod("cyberpunk_2077", "Mod0", engine.game_root)
    assert not alias.exists() and not alias.is_symlink()
