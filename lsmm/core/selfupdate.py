"""Update LSMM itself, depending on how it was installed.

* Git checkout (started with ``modlauncher-gui.py`` or ``pip install -e .``):
  fetch the tracked branch, fast-forward it, reinstall the Python
  dependencies when ``requirements.txt``/``pyproject.toml`` changed, restart.
  Local work is never overwritten: uncommitted changes to tracked files,
  local commits or a detached HEAD stop the update with an explanation.
* Flatpak: updates come from ``flatpak update``.
* Distribution packages (AUR, COPR ...): the package ships ``lsmm/_packaged.py``
  with ``PACKAGE_MANAGER`` and ``UPDATE_COMMAND``. LSMM then never updates
  itself and names that command instead.
* Anything else (pip): the GitHub release check in :mod:`lsmm.core.updater`
  points to the release page.
"""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)

FLATPAK_APP_ID = "io.github.pyromeister.lsmm"
DEPENDENCY_FILES = ("requirements.txt", "pyproject.toml")
_GIT_TIMEOUT = 60
_PIP_TIMEOUT = 600
_MAX_COMMITS = 15


def in_flatpak() -> bool:
    return os.environ.get("FLATPAK_ID") is not None or Path("/.flatpak-info").exists()


def repo_root() -> Path | None:
    """The git checkout LSMM runs from, or None."""
    root = Path(__file__).resolve().parent.parent.parent
    return root if (root / ".git").exists() else None


def packaged_info() -> tuple[str, str] | None:
    """(package manager, update command) when a distribution package set them.

    Packagers write ``lsmm/_packaged.py`` into the installed package, see
    ``packaging/aur/PKGBUILD``. The file is never part of the repository.
    """
    try:
        from lsmm import _packaged
    except ImportError:
        return None
    return (
        str(getattr(_packaged, "PACKAGE_MANAGER", "") or "your package manager"),
        str(getattr(_packaged, "UPDATE_COMMAND", "") or ""),
    )


def install_kind() -> str:
    """'flatpak', 'git' or 'package'."""
    if in_flatpak():
        return "flatpak"
    if packaged_info() is not None:
        return "package"
    if repo_root() is not None and shutil.which("git"):
        return "git"
    return "package"


def package_update_hint() -> str:
    if install_kind() == "flatpak":
        return f"Update with your software center or:  flatpak update {FLATPAK_APP_ID}"
    packaged = packaged_info()
    if packaged is not None:
        manager, command = packaged
        return f"Update with {manager}:  {command}" if command else f"Update with {manager}."
    return "Download the new release from GitHub or update with the package manager you installed it with."


class GitError(RuntimeError):
    pass


def _git(root: Path, *args: str, timeout: int = _GIT_TIMEOUT, strip: bool = True) -> str:
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", LC_ALL="C")
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True, text=True, timeout=timeout, env=env,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        raise GitError(f"git {args[0]} failed: {e}") from e
    if proc.returncode != 0:
        msg = (proc.stderr or proc.stdout).strip().splitlines()
        raise GitError(msg[-1] if msg else f"git {args[0]} exited with {proc.returncode}")
    return proc.stdout.strip() if strip else proc.stdout


@dataclass
class GitStatus:
    branch: str = ""
    upstream: str = ""
    behind: int = 0
    ahead: int = 0
    remote_head: str = ""
    commits: list[str] = field(default_factory=list)
    dirty_files: list[str] = field(default_factory=list)
    problem: str = ""  # why an update is not possible right now

    @property
    def update_available(self) -> bool:
        return self.behind > 0

    @property
    def can_update(self) -> bool:
        return self.behind > 0 and not self.problem


def check_git(root: Path, fetch: bool = True) -> GitStatus:
    """Compare the checkout with its upstream branch. Raises GitError on failure."""
    status = GitStatus()
    status.branch = _git(root, "rev-parse", "--abbrev-ref", "HEAD")
    if status.branch == "HEAD":
        status.problem = "The checkout is not on a branch (detached HEAD). Switch to a branch, e.g. git switch main."
        return status
    try:
        status.upstream = _git(root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    except GitError:
        status.problem = f"Branch '{status.branch}' does not track a remote branch."
        return status
    if fetch:
        remote = status.upstream.split("/", 1)[0]
        _git(root, "fetch", "--quiet", remote)
    counts = _git(root, "rev-list", "--left-right", "--count", "HEAD...@{u}").split()
    status.ahead, status.behind = int(counts[0]), int(counts[1])
    status.remote_head = _git(root, "rev-parse", "@{u}")
    if not status.behind:
        return status
    log_out = _git(root, "log", f"-n{_MAX_COMMITS}", "--format=%s", "HEAD..@{u}")
    status.commits = [line for line in log_out.splitlines() if line]
    porcelain = _git(root, "status", "--porcelain", "--untracked-files=no", strip=False)
    status.dirty_files = [line[3:] for line in porcelain.splitlines() if line.strip()]
    if status.dirty_files:
        status.problem = (
            "You have local changes that an update could overwrite: "
            + ", ".join(status.dirty_files[:5])
            + (" …" if len(status.dirty_files) > 5 else "")
            + ". Commit or stash them (git stash) first."
        )
    elif status.ahead:
        status.problem = (
            f"Your branch has {status.ahead} local commit(s) that are not on {status.upstream}. "
            "Update it by hand (git pull --rebase)."
        )
    return status


@dataclass
class UpdateResult:
    old_head: str
    new_head: str
    changed_files: list[str]
    deps: str = "unchanged"  # unchanged | installed | failed | manual
    deps_message: str = ""

    @property
    def updated(self) -> bool:
        return self.old_head != self.new_head


def _in_venv() -> bool:
    return sys.prefix != getattr(sys, "base_prefix", sys.prefix)


def install_dependencies(root: Path) -> tuple[str, str]:
    """Reinstall Python dependencies. Returns (state, message)."""
    cmd = f"pip install -r {root / 'requirements.txt'}"
    if not _in_venv():
        return "manual", f"The Python dependencies changed. Install them with:  {cmd}"
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "pip", "install", "--quiet", "-r", str(root / "requirements.txt")],
            capture_output=True, text=True, timeout=_PIP_TIMEOUT,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        return "failed", f"Installing the dependencies failed ({e}). Run:  {cmd}"
    if proc.returncode != 0:
        log.warning("pip install failed: %s", proc.stderr)
        return "failed", f"Installing the dependencies failed. Run:  {cmd}"
    return "installed", "Updated the Python dependencies."


def apply_git_update(root: Path) -> UpdateResult:
    """Fast-forward the checkout to its upstream. Never touches local changes."""
    status = check_git(root, fetch=False)
    if status.problem:
        raise GitError(status.problem)
    old = _git(root, "rev-parse", "HEAD")
    if status.behind:
        _git(root, "merge", "--ff-only", "--quiet", "@{u}")
    new = _git(root, "rev-parse", "HEAD")
    changed = _git(root, "diff", "--name-only", old, new).splitlines() if old != new else []
    result = UpdateResult(old, new, changed)
    if any(f in DEPENDENCY_FILES for f in changed):
        result.deps, result.deps_message = install_dependencies(root)
    log.info("Self-update %s -> %s (%d files, deps %s)", old[:8], new[:8], len(changed), result.deps)
    return result


def restart() -> None:  # pragma: no cover - replaces the running process
    """Start LSMM again with the same interpreter and arguments."""
    logging.shutdown()
    args = list(getattr(sys, "orig_argv", [sys.executable, *sys.argv]))[1:]
    os.execv(sys.executable, [sys.executable, *args])
