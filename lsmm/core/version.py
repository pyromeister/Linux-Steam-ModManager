"""The LSMM version, from one source: ``pyproject.toml``.

A source checkout reads ``pyproject.toml`` directly, so an older ``pip install``
of LSMM elsewhere on the system cannot report a stale version. Installed
packages (pip, Flatpak) use the package metadata, which pip builds from the
same file. A git checkout adds the commit, e.g. ``0.4.0-alpha (git 017796d)``.
"""
import re
from pathlib import Path

APP_NAME = "Linux-Steam-ModManager"
APP_SLUG = "lsmm"

_ROOT = Path(__file__).resolve().parent.parent.parent


def _from_pyproject(root: Path) -> str | None:
    try:
        text = (root / "pyproject.toml").read_text()
    except OSError:
        return None
    if not re.search(r'^name\s*=\s*"lsmm"', text, re.MULTILINE):
        return None
    m = re.search(r'^version\s*=\s*"([^"]+)"', text, re.MULTILINE)
    return m.group(1) if m else None


def _from_metadata() -> str | None:
    try:
        from importlib.metadata import version
        return version("lsmm")
    except Exception:
        return None


def git_commit(root: Path = _ROOT) -> str | None:
    """Short commit hash of a git checkout, read without running git."""
    git = root / ".git"
    try:
        head = (git / "HEAD").read_text().strip()
        if head.startswith("ref: "):
            ref = head[5:]
            ref_file = git / ref
            if ref_file.exists():
                head = ref_file.read_text().strip()
            else:
                head = ""
                for line in (git / "packed-refs").read_text().splitlines():
                    if line.endswith(" " + ref):
                        head = line.split()[0]
                        break
        return head[:7] if re.fullmatch(r"[0-9a-f]{40}", head) else None
    except OSError:
        return None


APP_VERSION = _from_pyproject(_ROOT) or _from_metadata() or "0.0.0"
__version__ = APP_VERSION
GIT_COMMIT = git_commit()
APP_VERSION_DISPLAY = f"{APP_VERSION} (git {GIT_COMMIT})" if GIT_COMMIT else APP_VERSION
