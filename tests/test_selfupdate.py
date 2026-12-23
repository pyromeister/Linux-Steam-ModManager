"""Self-update of a git checkout and the single version source."""
import subprocess

import pytest

from lsmm import cli
from lsmm.core import selfupdate, version


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True,
                          capture_output=True, text=True).stdout.strip()


def commit(repo, name, content, msg):
    (repo / name).write_text(content)
    git(repo, "add", name)
    git(repo, "commit", "-q", "-m", msg)


@pytest.fixture
def repos(tmp_path, monkeypatch):
    """(upstream working repo, local clone) linked through a bare remote."""
    for key, val in {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                     "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}.items():
        monkeypatch.setenv(key, val)
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    up = tmp_path / "upstream"
    subprocess.run(["git", "clone", "-q", str(bare), str(up)], check=True, capture_output=True)
    git(up, "checkout", "-q", "-b", "main")
    commit(up, "requirements.txt", "py7zr\n", "initial")
    git(up, "push", "-q", "-u", "origin", "main")
    local = tmp_path / "local"
    subprocess.run(["git", "clone", "-q", str(bare), str(local)], check=True)
    return up, local


def push_change(up, name="app.py", content="v2\n", msg="New feature"):
    commit(up, name, content, msg)
    git(up, "push", "-q")


def test_up_to_date(repos):
    _, local = repos
    status = selfupdate.check_git(local)
    assert status.branch == "main" and status.upstream == "origin/main"
    assert not status.update_available and not status.problem


def test_update_fast_forwards_and_lists_commits(repos, monkeypatch):
    up, local = repos
    push_change(up)
    status = selfupdate.check_git(local)
    assert status.behind == 1 and status.commits == ["New feature"] and status.can_update
    called = []
    monkeypatch.setattr(selfupdate, "install_dependencies", lambda root: called.append(root))
    result = selfupdate.apply_git_update(local)
    assert result.updated and result.changed_files == ["app.py"]
    assert result.deps == "unchanged" and not called
    assert (local / "app.py").read_text() == "v2\n"


def test_local_changes_are_never_overwritten(repos):
    up, local = repos
    push_change(up, "requirements.txt", "py7zr\ndefusedxml\n")
    (local / "requirements.txt").write_text("my edit\n")
    status = selfupdate.check_git(local)
    assert status.update_available and not status.can_update
    assert "requirements.txt" in status.problem
    with pytest.raises(selfupdate.GitError):
        selfupdate.apply_git_update(local)
    assert (local / "requirements.txt").read_text() == "my edit\n"


def test_untracked_files_do_not_block(repos):
    up, local = repos
    push_change(up)
    (local / "notes.txt").write_text("mine")
    assert selfupdate.check_git(local).can_update


def test_local_commits_block_update(repos):
    up, local = repos
    push_change(up)
    commit(local, "mine.py", "x", "local work")
    status = selfupdate.check_git(local)
    assert status.ahead == 1 and not status.can_update and "local commit" in status.problem


def test_detached_head_is_reported(repos):
    _, local = repos
    git(local, "checkout", "-q", "--detach")
    assert "detached" in selfupdate.check_git(local).problem


def test_changed_dependencies_outside_venv_ask_user(repos, monkeypatch):
    up, local = repos
    push_change(up, "requirements.txt", "py7zr\ndefusedxml\n", "Add dependency")
    monkeypatch.setattr(selfupdate, "_in_venv", lambda: False)
    selfupdate.check_git(local)
    result = selfupdate.apply_git_update(local)
    assert result.deps == "manual" and "pip install -r" in result.deps_message


def test_changed_dependencies_in_venv_run_pip(repos, monkeypatch):
    up, local = repos
    push_change(up, "pyproject.toml", "[project]\n", "Bump")
    monkeypatch.setattr(selfupdate, "_in_venv", lambda: True)
    calls = []

    class Proc:
        returncode = 0
        stderr = ""

    real_run = subprocess.run

    def fake_run(cmd, **kw):
        if "pip" in cmd:
            calls.append(cmd)
            return Proc()
        return real_run(cmd, **kw)

    monkeypatch.setattr(selfupdate.subprocess, "run", fake_run)
    selfupdate.check_git(local)
    result = selfupdate.apply_git_update(local)
    assert result.deps == "installed" and calls and "requirements.txt" in calls[0][-1]


def test_install_kind(monkeypatch, tmp_path):
    monkeypatch.setenv("FLATPAK_ID", "io.github.pyromeister.lsmm")
    assert selfupdate.install_kind() == "flatpak"
    assert "flatpak update" in selfupdate.package_update_hint()
    monkeypatch.delenv("FLATPAK_ID")
    monkeypatch.setattr(selfupdate, "in_flatpak", lambda: False)
    monkeypatch.setattr(selfupdate, "repo_root", lambda: None)
    assert selfupdate.install_kind() == "package"
    monkeypatch.setattr(selfupdate, "repo_root", lambda: tmp_path)
    monkeypatch.setattr(selfupdate.shutil, "which", lambda name: "/usr/bin/git")
    assert selfupdate.install_kind() == "git"


def test_distro_package_never_self_updates(monkeypatch, tmp_path, capsys):
    import sys
    import types
    import lsmm
    marker = types.ModuleType("lsmm._packaged")
    marker.PACKAGE_MANAGER = "your AUR helper"
    marker.UPDATE_COMMAND = "paru -Syu lsmm"
    monkeypatch.setitem(sys.modules, "lsmm._packaged", marker)
    monkeypatch.setattr(lsmm, "_packaged", marker, raising=False)
    monkeypatch.setattr(selfupdate, "in_flatpak", lambda: False)
    # Even inside a git checkout the package's own marker wins.
    monkeypatch.setattr(selfupdate, "repo_root", lambda: tmp_path)
    monkeypatch.setattr(selfupdate, "check_git", lambda *a, **k: pytest.fail("must not touch git"))
    assert selfupdate.install_kind() == "package"
    assert selfupdate.package_update_hint() == "Update with your AUR helper:  paru -Syu lsmm"
    assert cli.main(["self-update"]) == 0
    assert "paru -Syu lsmm" in capsys.readouterr().out


def test_checkout_has_no_package_marker():
    assert selfupdate.packaged_info() is None


def test_cli_self_update_for_packages(monkeypatch, capsys):
    monkeypatch.setattr(selfupdate, "install_kind", lambda: "flatpak")
    monkeypatch.setenv("FLATPAK_ID", "x")
    assert cli.main(["self-update"]) == 0
    assert "flatpak update" in capsys.readouterr().out


def test_cli_self_update_git(repos, monkeypatch, capsys):
    up, local = repos
    push_change(up)
    monkeypatch.setattr(selfupdate, "install_kind", lambda: "git")
    monkeypatch.setattr(selfupdate, "repo_root", lambda: local)
    assert cli.main(["self-update", "--check"]) == 0
    assert "New feature" in capsys.readouterr().out and not (local / "app.py").exists()
    assert cli.main(["self-update"]) == 0
    assert (local / "app.py").exists()


def test_cli_version(capsys):
    with pytest.raises(SystemExit):
        cli.main(["--version"])
    assert version.APP_VERSION in capsys.readouterr().out


# ── Version source ───────────────────────────────────────────────────────────

def test_version_comes_from_pyproject_not_stale_install(tmp_path):
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "lsmm"\nversion = "9.9.9"\n')
    assert version._from_pyproject(tmp_path) == "9.9.9"
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "other"\nversion = "1.0"\n')
    assert version._from_pyproject(tmp_path) is None


def test_repo_version_matches_pyproject():
    import re
    from pathlib import Path
    text = (Path(__file__).parent.parent / "pyproject.toml").read_text()
    assert version.APP_VERSION == re.search(r'^version\s*=\s*"([^"]+)"', text, re.M).group(1)


def test_git_commit_reads_loose_and_packed_refs(tmp_path):
    sha = "a" * 40
    git_dir = tmp_path / ".git"
    (git_dir / "refs/heads").mkdir(parents=True)
    (git_dir / "HEAD").write_text("ref: refs/heads/main\n")
    (git_dir / "refs/heads/main").write_text(sha + "\n")
    assert version.git_commit(tmp_path) == "aaaaaaa"
    (git_dir / "refs/heads/main").unlink()
    (git_dir / "packed-refs").write_text(f"# pack\n{'b' * 40} refs/heads/main\n")
    assert version.git_commit(tmp_path) == "bbbbbbb"
    (git_dir / "HEAD").write_text("c" * 40)
    assert version.git_commit(tmp_path) == "ccccccc"
    assert version.git_commit(tmp_path / "nope") is None
