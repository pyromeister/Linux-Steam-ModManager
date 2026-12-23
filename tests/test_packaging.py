"""Packaging metadata stays in step (issue #83)."""
import re
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    tomllib = None

import pytest

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "flatpak" / "io.github.pyromeister.lsmm.yml"


def _runtime_dependencies() -> list[str]:
    text = (ROOT / "pyproject.toml").read_text()
    if tomllib is None:
        pytest.skip("tomllib needs Python 3.11+")
    deps = tomllib.loads(text)["project"]["dependencies"]
    return [re.split(r"[<>=!~\[ ;]", d, maxsplit=1)[0].lower() for d in deps]


def test_every_python_dependency_is_bundled_in_the_flatpak():
    manifest = MANIFEST.read_text().lower().replace("-", "_")
    for dep in _runtime_dependencies():
        wheel = dep.replace("-", "_")
        assert f"/{wheel}_" in manifest, f"{dep} is not bundled in {MANIFEST.name}"


def test_flatpak_bundles_unrar_for_rar_archives():
    assert "name: unrar" in MANIFEST.read_text()


def test_readme_lists_system_dependencies_for_each_distro():
    readme = (ROOT / "README.md").read_text()
    for command in ("sudo apt install", "sudo dnf install", "sudo pacman -S"):
        line = next(line for line in readme.splitlines() if line.startswith(command))
        assert "unrar" in line and ("gtk4" in line or "gtk-4.0" in line), line


def test_requirements_txt_matches_pyproject():
    lines = (ROOT / "requirements.txt").read_text().splitlines()
    reqs = [line.strip() for line in lines if line.strip() and not line.startswith("#")]
    if tomllib is None:
        pytest.skip("tomllib needs Python 3.11+")
    deps = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["dependencies"]
    assert sorted(reqs) == sorted(deps)


def test_aur_package_matches_pyproject():
    pkgbuild = (ROOT / "packaging" / "aur" / "PKGBUILD").read_text()
    version = re.search(r'^version = "(.+)"$', (ROOT / "pyproject.toml").read_text(), re.MULTILINE).group(1)
    assert f"\npkgver={version}\n" in pkgbuild
    for dep in _runtime_dependencies():
        assert f"'python-{dep}'" in pkgbuild, f"{dep} is missing in the PKGBUILD"
    assert "lsmm/_packaged.py" in pkgbuild  # self-update stays off
