"""CLI smoke and command tests (issue #91). No network, no writes outside tmp_path."""
from unittest.mock import MagicMock

import pytest

from lsmm import cli


@pytest.fixture(autouse=True)
def isolated_log(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "LOG_PATH", tmp_path / "state" / "lsmm.log")
    monkeypatch.setattr(cli, "_setup_logging", lambda: None)


@pytest.fixture()
def engine(monkeypatch):
    eng = MagicMock()
    eng.profile = {"name": "Test Game"}
    eng.has_load_order = True
    eng.has_script_extender = True
    eng.list_mods.return_value = [
        {"name": "Active Mod", "active": True},
        {"name": "Inactive Mod", "active": False},
    ]
    eng.get_load_order.return_value = ["Base.esm", "Active Mod.esp"]
    eng.paths.verify.return_value = []
    loaded = []

    def fake_load(game):
        loaded.append(game)
        return eng

    monkeypatch.setattr(cli, "_load_engine", fake_load)
    eng.loaded_games = loaded
    return eng


# ── Parser / help ────────────────────────────────────────────────────────────

def test_help_exits_zero(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["--help"])
    assert exc.value.code == 0
    assert "Linux Steam ModManager" in capsys.readouterr().out


def test_unknown_command_fails_with_message(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["--game", "starfield", "frobnicate"])
    assert exc.value.code != 0
    assert "invalid choice" in capsys.readouterr().err


def test_missing_command_fails(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["--game", "starfield"])
    assert exc.value.code != 0


def test_missing_required_argument_fails(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["uninstall"])
    assert exc.value.code != 0


def test_game_defaults_to_starfield(engine):
    assert cli.main(["list"]) == 0
    assert engine.loaded_games == ["starfield"]


# ── Commands ─────────────────────────────────────────────────────────────────

def test_games_lists_bundled_profiles_without_engine(capsys, monkeypatch):
    monkeypatch.setattr(cli, "_load_engine", lambda game: pytest.fail("engine not needed"))
    assert cli.main(["games"]) == 0
    out = capsys.readouterr().out
    assert "starfield" in out
    assert "Available Games" in out


def test_list_prints_mods_and_load_order(engine, capsys):
    assert cli.main(["--game", "skyrimse", "list"]) == 0
    out = capsys.readouterr().out
    assert "[✓] Active Mod" in out
    assert "[✗] Inactive Mod" in out
    assert "Base.esm" in out
    assert engine.loaded_games == ["skyrimse"]


def test_list_empty(engine, capsys):
    engine.list_mods.return_value = []
    engine.has_load_order = False
    assert cli.main(["list"]) == 0
    out = capsys.readouterr().out
    assert "(none)" in out
    assert "Load Order" not in out


def test_install_calls_engine(engine, tmp_path):
    archive = tmp_path / "mod.zip"
    archive.write_bytes(b"PK")
    assert cli.main(["install", str(archive), "My Mod"]) == 0
    engine.install.assert_called_once_with(archive, "My Mod")


def test_install_with_variant(engine, tmp_path):
    archive = tmp_path / "mod.zip"
    archive.write_bytes(b"PK")
    assert cli.main(["install", str(archive), "--variant", "Only Melee"]) == 0
    engine.install.assert_called_once_with(archive, None, variant="Only Melee")


def test_install_lists_variants_when_archive_has_several(engine, tmp_path, capsys):
    from lsmm.core.installer import ArchiveVariantsError
    archive = tmp_path / "mod.zip"
    archive.write_bytes(b"PK")
    engine.install.side_effect = ArchiveVariantsError(["A", "B"], ["x"])
    with pytest.raises(SystemExit) as exc:
        cli.main(["install", str(archive)])
    assert exc.value.code == 1
    out = capsys.readouterr().out
    assert '--variant "A"' in out and '--variant "B"' in out


def test_install_missing_file_fails(engine, tmp_path, capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["install", str(tmp_path / "missing.zip")])
    assert exc.value.code == 1
    assert "File not found" in capsys.readouterr().out
    engine.install.assert_not_called()


@pytest.mark.parametrize("command,method", [
    ("uninstall", "uninstall"),
    ("enable", "enable_mod"),
    ("disable", "disable_mod"),
])
def test_mod_name_commands(engine, command, method):
    assert cli.main([command, "Some Mod"]) == 0
    getattr(engine, method).assert_called_once_with("Some Mod")


def test_order_shows_load_order(engine, capsys):
    assert cli.main(["order"]) == 0
    out = capsys.readouterr().out
    assert "0. Base.esm" in out
    engine.move_mod.assert_not_called()


def test_order_moves_mod(engine, capsys):
    assert cli.main(["order", "Active Mod.esp", "0"]) == 0
    engine.move_mod.assert_called_once_with("Active Mod.esp", 0)
    assert "Moved" in capsys.readouterr().out


def test_order_without_load_order_support(engine, capsys):
    engine.has_load_order = False
    assert cli.main(["order"]) == 0
    assert "does not support load order" in capsys.readouterr().out


def test_order_rejects_non_integer_position(engine):
    with pytest.raises(SystemExit) as exc:
        cli.main(["order", "Mod", "first"])
    assert exc.value.code != 0


def test_setup_se(engine):
    assert cli.main(["setup-se"]) == 0
    engine.setup_script_extender.assert_called_once()


def test_setup_se_without_script_extender(engine, capsys):
    engine.has_script_extender = False
    assert cli.main(["setup-se"]) == 0
    assert "No script extender" in capsys.readouterr().out
    engine.setup_script_extender.assert_not_called()


def test_setup_ini(engine):
    assert cli.main(["setup-ini"]) == 0
    engine.ensure_ini.assert_called_once()


def test_check_all_good(engine, capsys):
    assert cli.main(["check"]) == 0
    assert "All paths verified" in capsys.readouterr().out


def test_check_reports_warnings(engine, capsys):
    engine.paths.verify.return_value = ["Game root not found"]
    assert cli.main(["check"]) == 0
    assert "⚠ Game root not found" in capsys.readouterr().out


# ── Error handling ───────────────────────────────────────────────────────────

def test_unknown_game_gives_message_not_traceback(capsys):
    assert cli.main(["--game", "no-such-game", "list"]) == 1
    err = capsys.readouterr().err
    assert "Error: No profile for 'no-such-game'" in err
    assert "Traceback" not in err


def test_engine_error_returns_one(engine, capsys):
    engine.uninstall.side_effect = RuntimeError("mod is not installed")
    assert cli.main(["uninstall", "Ghost"]) == 1
    err = capsys.readouterr().err
    assert "Error: mod is not installed" in err
    assert "Details:" in err


def test_keyboard_interrupt_returns_130(engine, capsys):
    engine.list_mods.side_effect = KeyboardInterrupt
    assert cli.main(["list"]) == 130
