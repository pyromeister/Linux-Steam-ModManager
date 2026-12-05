import os
import tempfile
from pathlib import Path

# Point HOME at a throwaway directory *before* lsmm is imported. lsmm computes
# its config/data/staging paths from Path.home() at import time, so this keeps
# every test away from the real user's mods, manifest and Steam config.
_TEST_HOME = tempfile.mkdtemp(prefix="lsmm-test-home-")
os.environ["HOME"] = _TEST_HOME

import pytest  # noqa: E402

from lsmm.core import installer, staging  # noqa: E402


@pytest.fixture(autouse=True)
def reset_migration_flag():
    """Reset the module-level migration guard between tests."""
    installer._migration_done = False
    yield
    installer._migration_done = False


@pytest.fixture()
def fake_manifest_path(tmp_path, monkeypatch):
    """Point MANIFEST_PATH to a temp file so tests never touch the real user path."""
    path = tmp_path / "installed_mods.json"
    monkeypatch.setattr(installer, "MANIFEST_PATH", path)
    return path


@pytest.fixture()
def lsmm_data(tmp_path, monkeypatch) -> Path:
    """Redirect manifest, archive cache, backups and staging into tmp_path.

    Returns the data root. Use it for engine tests that install or uninstall.
    """
    root = tmp_path / "lsmm-data"
    monkeypatch.setattr(installer, "MANIFEST_PATH", root / "installed_mods.json")
    monkeypatch.setattr(installer, "ARCHIVES_DIR", root / "archives")
    monkeypatch.setattr(installer, "BACKUPS_DIR", root / "backups")
    monkeypatch.setattr(staging, "STAGING_ROOT", root / "staging")
    return root
