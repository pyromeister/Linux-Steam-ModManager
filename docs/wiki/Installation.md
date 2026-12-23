# Installation

The [README](https://github.com/pyromeister/Linux-Steam-ModManager#installation) has the short version. This page has all the details: system packages per distribution, running from a checkout, updating, and optional tools.

## Flatpak

*Flathub release not published yet.*

Build it locally as described in [`flatpak/README.md`](https://github.com/pyromeister/Linux-Steam-ModManager/blob/main/flatpak/README.md), or
take the `lsmm-x86_64.flatpak` bundle from the artifacts of a recent
[CI run on `main`](https://github.com/pyromeister/Linux-Steam-ModManager/actions/workflows/ci.yml?query=branch%3Amain)
and install it with `flatpak install --user lsmm.flatpak`. The Flatpak
registers the `nxm://` handler itself.

## Arch Linux (AUR)

*Not on the AUR yet, planned for 1.0.* The
[`PKGBUILD`](https://github.com/pyromeister/Linux-Steam-ModManager/tree/main/packaging/aur)
is in the repository.

## From source

LSMM needs Python 3.10+, GTK 4 and libadwaita 1.x with their GObject
introspection data (PyGObject), and `unrar` for `.rar` archives. `.zip` and
`.7z` are handled in Python (`py7zr`), so no 7-Zip binary is required.

1. Install the system packages.

Ubuntu/Debian (`unrar` is in the *multiverse* / *non-free* component):

```bash
sudo apt install python3-venv python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 unrar
```

Fedora (`unrar` comes from RPM Fusion *nonfree*):

```bash
sudo dnf install python3-gobject gtk4 libadwaita unrar
```

Arch:

```bash
sudo pacman -S python-gobject gtk4 libadwaita unrar
```

2. Clone and install into a virtual environment. `--system-site-packages`
   lets the venv use the distribution's PyGObject, which is much easier than
   building it with pip (that needs the cairo and gobject-introspection
   development headers):

```bash
git clone https://github.com/pyromeister/Linux-Steam-ModManager.git
cd Linux-Steam-ModManager
python3 -m venv --system-site-packages .venv
.venv/bin/pip install .
.venv/bin/lsmm-gui
```

The Python dependencies (`py7zr`, `defusedxml`) are installed by pip.

### Running from the checkout

To run straight from the checkout without installing, install the Python
dependencies once and start the scripts in the repository root:

```bash
pip install -r requirements.txt
python3 modlauncher-gui.py      # GUI
python3 modlauncher.py --help   # CLI
```

If a dependency is missing, the scripts say which one and how to install it.
`pip install ".[gui]"` additionally installs PyGObject from PyPI; only use it
if your distribution does not package PyGObject.

## Updating

No manual `git pull` needed: on launch (and with
*Settings → App Updates → Check Now*) LSMM looks for new commits on your branch
and offers **Update & Restart**. It only fast-forwards, reinstalls the Python
dependencies when they changed (inside a venv; otherwise it shows the `pip`
command), and stops with an explanation if you have uncommitted changes or
local commits. From a terminal: `python3 modlauncher.py self-update`
(`--check` only looks). Flatpak installs update with `flatpak update`,
distribution packages with your package manager: LSMM never updates itself there,
it only tells you when a new version is out.

## Optional tools

Used when present:

| Tool | Used for |
|---|---|
| `unrar` | Installing `.rar` archives (without it, only `.rar` installs fail) |
| [LOOT](https://loot.github.io/) (native or Flatpak) | "Sort with LOOT" for Bethesda games |
| `protontricks` | Running REDmod deployment for Cyberpunk 2077 |
| `xdg-open` | Opening Nexus pages and launching games through Steam |

## Next steps

After the first start, the [User Guide](User-Guide) walks through every tab. If something does not work, see [Troubleshooting](Troubleshooting).
