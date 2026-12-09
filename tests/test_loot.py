"""Tests for lsmm.core.loot — LOOT detection and sort invocation."""

import subprocess
from unittest.mock import patch, MagicMock

import pytest

from lsmm.core import loot
from lsmm.core.loot import detect_loot, loot_game_id, sort_with_loot


# ── detect_loot ───────────────────────────────────────────────────────────────

def test_detect_loot_returns_native_when_on_path():
    with patch("lsmm.core.loot.shutil.which", return_value="/usr/bin/loot"):
        result = detect_loot()
    assert result == ["loot"]


def test_detect_loot_returns_flatpak_when_only_flatpak_installed():
    def which_side_effect(cmd):
        return "/usr/bin/flatpak" if cmd == "flatpak" else None

    with patch("lsmm.core.loot.shutil.which", side_effect=which_side_effect), \
         patch("lsmm.core.loot.subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(returncode=0)
        result = detect_loot()

    assert result == ["flatpak", "run", "io.github.loot.loot"]


def test_detect_loot_returns_none_when_neither_available():
    with patch("lsmm.core.loot.shutil.which", return_value=None):
        result = detect_loot()
    assert result is None


def test_detect_loot_skips_flatpak_check_when_native_found():
    with patch("lsmm.core.loot.shutil.which", return_value="/usr/bin/loot"), \
         patch("lsmm.core.loot.subprocess.run") as mock_run:
        detect_loot()
    mock_run.assert_not_called()


# ── loot_game_id ──────────────────────────────────────────────────────────────

def test_loot_game_id_skyrim_se():
    assert loot_game_id({"slug": "skyrim_se"}) == "Skyrim Special Edition"


def test_loot_game_id_fallout4():
    assert loot_game_id({"slug": "fallout4"}) == "Fallout4"


def test_loot_game_id_starfield():
    assert loot_game_id({"slug": "starfield"}) == "Starfield"


def test_loot_game_id_returns_none_for_unknown_slug():
    assert loot_game_id({"slug": "planet_crafter"}) is None


# ── sort_with_loot ────────────────────────────────────────────────────────────

def test_sort_with_loot_raises_when_loot_not_detected(tmp_path):
    with patch("lsmm.core.loot.detect_loot", return_value=None):
        try:
            sort_with_loot({"slug": "skyrim_se"}, tmp_path)
            assert False, "Expected RuntimeError"
        except RuntimeError:
            pass


def test_sort_with_loot_raises_when_game_not_in_mapping(tmp_path):
    with patch("lsmm.core.loot.detect_loot", return_value=["loot"]):
        try:
            sort_with_loot({"slug": "planet_crafter"}, tmp_path)
            assert False, "Expected RuntimeError"
        except RuntimeError:
            pass


def test_sort_with_loot_invokes_correct_command(tmp_path):
    with patch("lsmm.core.loot.detect_loot", return_value=["loot"]), \
         patch("lsmm.core.loot.subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(returncode=0)
        sort_with_loot({"slug": "skyrim_se"}, tmp_path)

    mock_run.assert_called_once()
    cmd = mock_run.call_args[0][0]
    assert cmd[0] == "loot"
    assert "--game" in cmd
    assert cmd[cmd.index("--game") + 1] == "Skyrim Special Edition"
    assert "--game-path" in cmd
    assert cmd[cmd.index("--game-path") + 1] == str(tmp_path)
    assert "--auto-sort" in cmd


def test_sort_with_loot_propagates_nonzero_exit(tmp_path):
    with patch("lsmm.core.loot.detect_loot", return_value=["loot"]), \
         patch("lsmm.core.loot.subprocess.run") as mock_run:
        mock_run.side_effect = subprocess.CalledProcessError(1, "loot")
        try:
            sort_with_loot({"slug": "skyrim_se"}, tmp_path)
            assert False, "Expected CalledProcessError"
        except subprocess.CalledProcessError:
            pass


# ── Flatpak sandbox detection ─────────────────────────────────────────────────

def test_detect_loot_inside_flatpak_uses_flatpak_spawn():
    with patch("lsmm.core.loot._in_flatpak", return_value=True), \
         patch("lsmm.core.loot.subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(returncode=0)
        result = detect_loot()
    assert result == ["flatpak-spawn", "--host", "flatpak", "run", "io.github.loot.loot"]


def test_detect_loot_inside_flatpak_returns_none_when_not_installed():
    with patch("lsmm.core.loot._in_flatpak", return_value=True), \
         patch("lsmm.core.loot.subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(returncode=1)
        result = detect_loot()
    assert result is None


def test_sort_with_loot_flatpak_command_prefix(tmp_path):
    flatpak_cmd = ["flatpak", "run", "io.github.loot.loot"]
    with patch("lsmm.core.loot.detect_loot", return_value=flatpak_cmd), \
         patch("lsmm.core.loot.subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(returncode=0)
        sort_with_loot({"slug": "fallout4"}, tmp_path)

    cmd = mock_run.call_args[0][0]
    assert cmd[:3] == flatpak_cmd
    assert "--game" in cmd
    assert cmd[cmd.index("--game") + 1] == "Fallout4"


# ── Installing LOOT (#105) ────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def _fresh_install_guard():
    loot.reset_install_guard()
    yield
    loot.reset_install_guard()


def _which(*present):
    return lambda cmd: f"/usr/bin/{cmd}" if cmd in present else None


def test_plan_prefers_flatpak():
    with patch("lsmm.core.loot._in_flatpak", return_value=False), \
         patch("lsmm.core.loot.shutil.which", side_effect=_which("flatpak", "apt")):
        plan = loot.loot_install_plan()
    assert plan.kind == "flatpak"
    assert plan.command == "flatpak install flathub io.github.loot.loot"


def test_plan_inside_flatpak_sandbox_uses_host_flatpak():
    with patch("lsmm.core.loot._in_flatpak", return_value=True), \
         patch("lsmm.core.loot.shutil.which", return_value=None):
        assert loot.loot_install_plan().kind == "flatpak"
        assert loot._flatpak_install_args()[:3] == ["flatpak-spawn", "--host", "flatpak"]


@pytest.mark.parametrize("manager, install", [
    ("apt", "sudo apt install flatpak"),
    ("dnf", "sudo dnf install flatpak"),
    ("pacman", "sudo pacman -S flatpak"),
    ("zypper", "sudo zypper install flatpak"),
])
def test_plan_package_manager_shows_commands(manager, install):
    with patch("lsmm.core.loot._in_flatpak", return_value=False), \
         patch("lsmm.core.loot.shutil.which", side_effect=_which(manager)):
        plan = loot.loot_install_plan()
    assert plan.kind == "package_manager" and plan.package_manager == manager
    assert plan.command.splitlines()[0] == install
    assert plan.command.endswith("flatpak install flathub io.github.loot.loot")


def test_plan_falls_back_to_link():
    with patch("lsmm.core.loot._in_flatpak", return_value=False), \
         patch("lsmm.core.loot.shutil.which", return_value=None):
        assert loot.loot_install_plan().kind == "link"


def test_install_runs_flatpak_noninteractive_and_redetects():
    with patch("lsmm.core.loot._in_flatpak", return_value=False), \
         patch("lsmm.core.loot.shutil.which", side_effect=_which("flatpak")), \
         patch("lsmm.core.loot.subprocess.run", return_value=MagicMock(returncode=0)) as run, \
         patch("lsmm.core.loot.detect_loot", return_value=["flatpak", "run", "io.github.loot.loot"]):
        assert loot.install_loot_flatpak() == ["flatpak", "run", "io.github.loot.loot"]
    args = run.call_args[0][0]
    assert args == ["flatpak", "install", "--noninteractive", "flathub", "io.github.loot.loot"]


def test_install_failure_reports_flatpak_error():
    failed = MagicMock(returncode=1, stderr="error: No remote refs found for 'flathub'\n", stdout="")
    with patch("lsmm.core.loot._in_flatpak", return_value=False), \
         patch("lsmm.core.loot.shutil.which", side_effect=_which("flatpak")), \
         patch("lsmm.core.loot.subprocess.run", return_value=failed):
        with pytest.raises(RuntimeError, match="No remote refs"):
            loot.install_loot_flatpak()


def test_install_is_one_shot_per_run_and_cannot_loop():
    """A caller that retries in a loop starts flatpak exactly once (loop protection)."""
    with patch("lsmm.core.loot._in_flatpak", return_value=False), \
         patch("lsmm.core.loot.shutil.which", side_effect=_which("flatpak")), \
         patch("lsmm.core.loot.subprocess.run",
               return_value=MagicMock(returncode=1, stderr="boom", stdout="")) as run:
        errors = []
        for _ in range(50):
            try:
                loot.install_loot_flatpak()
            except RuntimeError as error:
                errors.append(str(error))
    assert run.call_count == 1
    assert len(errors) == 50
    assert all("already attempted" in e for e in errors[1:])


def test_install_guard_holds_under_concurrent_calls():
    import threading
    started = []
    with patch("lsmm.core.loot._in_flatpak", return_value=False), \
         patch("lsmm.core.loot.shutil.which", side_effect=_which("flatpak")), \
         patch("lsmm.core.loot.subprocess.run",
               side_effect=lambda *a, **k: started.append(1) or MagicMock(returncode=0)), \
         patch("lsmm.core.loot.detect_loot", return_value=["loot"]):
        def attempt():
            try:
                loot.install_loot_flatpak()
            except RuntimeError:
                pass
        threads = [threading.Thread(target=attempt) for _ in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    assert len(started) == 1


def test_install_timeout_is_reported():
    with patch("lsmm.core.loot._in_flatpak", return_value=False), \
         patch("lsmm.core.loot.shutil.which", side_effect=_which("flatpak")), \
         patch("lsmm.core.loot.subprocess.run",
               side_effect=subprocess.TimeoutExpired("flatpak", 1)):
        with pytest.raises(RuntimeError, match="timed out"):
            loot.install_loot_flatpak(timeout=1)
