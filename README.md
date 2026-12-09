# Linux Steam ModManager (LSMM)

<p align="center">
  <img src="assets/icon.png" width="96" alt="LSMM Logo"/>
</p>

<p align="center">
  Native Linux mod manager for Steam games — built for the Steam Deck.
</p>

<p align="center">
  <a href="#installation">Install</a> · <a href="#supported-games">Supported Games</a> · <a href="https://github.com/pyromeister/Linux-Steam-ModManager/wiki">Wiki</a> · <a href="https://github.com/pyromeister/Linux-Steam-ModManager/issues">Issues</a>
</p>

> ⚠️ **Alpha software.** Core install/manage flows work for several games, but expect rough edges. Keep backups before using LSMM with large or important mod setups.

---

## What it does

LSMM is a native GTK4/libadwaita mod manager that handles the mod lifecycle — archive install, enable/disable, load order, uninstall, backups, Nexus downloads, and profile management — without running the manager itself through Wine or Proton.

**Who it's for:** Steam Deck users and Linux gamers who want a native alternative to running Vortex or MO2 through Wine.

<p align="center">
  <img src="docs/screenshots/mods.png" width="820" alt="LSMM mod list for Cyberpunk 2077 with release dates and conflict hints"/>
</p>

<p align="center">
  <img src="docs/screenshots/profiles.png" width="405" alt="Mod profiles"/>
  <img src="docs/screenshots/problems.png" width="405" alt="Problems filter showing mods that share files"/>
</p>

<sub>Screenshots use a sample mod list and no game artwork. They are rendered with <code>dev-tools/screenshots.py</code>.</sub>

---

## Features

**Installation**
- Install from `.zip`, `.7z`, and `.rar` archives with automatic structure detection
- **NXM links** — click “Mod Manager Download” on Nexus Mods and let LSMM handle the download/install flow
- FOMOD installer support for complex multi-choice mods (also for NXM downloads)
- Archives that ship alternative versions in separate folders ask which one to install; the choice is kept for updates
- Conflict detection before install; backup + restore on uninstall
- Archive cache for installed mods

**Mod management**
- Enable/disable mods without uninstalling
- Drag-and-drop load order reordering where the engine supports it
- LOOT-assisted sorting for supported Bethesda games when LOOT is installed
- Search and alphabetic sort in the mod list
- Named mod profiles/loadouts per game
- Path overrides for game root, data directory, Proton prefix, and script-extender paths

**Game-specific support**
- Bethesda plugin management and script-extender helpers for SFSE, SKSE, F4SE, and NVSE
- Cyberpunk 2077 support for ArchiveXL, redscript, Cyber Engine Tweaks, RED4ext, and REDmod
- BepInEx framework setup for supported Unity games; under Proton LSMM sets the `winhttp` DLL override in the Steam launch options itself (your other options are kept)
- SMAPI setup for Stardew Valley and native load-order management for RimWorld

**Nexus Mods integration**
- Requires a free [Nexus API key](https://www.nexusmods.com/users/myaccount?tab=api)
- NXM download handling with expiry/error feedback
- Collection import and collection update checks
- Mod update checks and “update all” flow
- Release date of each mod (Nexus upload date, else install date), sort by oldest/newest and an “Old” filter for mods older than two years: the first suspects when a game patch breaks things. The date comes with the update check, no extra Nexus request
- Conflict hints in the mod list: a mod that shares files with another one says which (“Overwrites 2 files of ArchiveXL”), and a “Problems” filter lists them all
- Downloads button in the header: running download, queue (with Clear Queue) and the last installs, from any tab
- Optional game colour: the accent follows the selected game's Steam artwork (Settings › Appearance › Game colour as accent)
- Version and file size metadata in the mod list when available

**Linux / Steam Deck support**
- Native Steam, Flatpak Steam, and Snap Steam root detection
- Multi-library support including SD card libraries under `/run/media`
- First-run Steam path picker when auto-detection is ambiguous
- Linux case-sensitivity normalization for common Windows-packed mod folders
- Script extender detection/setup helpers for supported Bethesda games
- Self-update checks against GitHub releases, with snooze/disable options
- Rotating log file at `~/.local/state/linux-mod-manager/lsmm.log`

---

## Installation

**Option A — Flatpak** *(local build supported; Flathub release not published yet)*

See [`flatpak/README.md`](flatpak/README.md) for local Flatpak build/run instructions and NXM handler notes.

**Option B — from source**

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

**Updating a git checkout.** No manual `git pull` needed: on launch (and with
*Settings → App Updates → Check Now*) LSMM looks for new commits on your branch
and offers **Update & Restart**. It only fast-forwards, reinstalls the Python
dependencies when they changed (inside a venv; otherwise it shows the `pip`
command), and stops with an explanation if you have uncommitted changes or
local commits. From a terminal: `python3 modlauncher.py self-update`
(`--check` only looks). Flatpak installs update with `flatpak update`.

Optional tools, used when present:

| Tool | Used for |
|---|---|
| `unrar` | Installing `.rar` archives (without it, only `.rar` installs fail) |
| [LOOT](https://loot.github.io/) (native or Flatpak) | "Sort with LOOT" for Bethesda games |
| `protontricks` | Running REDmod deployment for Cyberpunk 2077 |
| `xdg-open` | Opening Nexus pages and launching games through Steam |

---

## Usage

Open the GUI:

```bash
lsmm-gui
```

Basic CLI examples:

```bash
lsmm games
lsmm --game starfield check
lsmm --game starfield install ~/Downloads/SomeMod.zip
lsmm --game starfield list
lsmm --game starfield order
lsmm --game starfield uninstall MyModName
lsmm --game cyberpunk_2077 install ~/Downloads/Mod.zip --variant "Option A"  # archives with alternatives
lsmm qa-report -o qa-report.md   # system facts for release QA, changes nothing
```

Full command reference: [CLI Reference](https://github.com/pyromeister/Linux-Steam-ModManager/wiki/CLI-Reference)

---

## Supported Games

Bundled profiles are generated from `lsmm/games/*.json`.

| Engine | Bundled games |
|--------|---------------|
| Bethesda | Starfield, Skyrim Special Edition, Fallout 4, Fallout: New Vegas |
| BepInEx | The Planet Crafter, Craftopia |
| RED4 | Cyberpunk 2077 |
| ModFolder / SMAPI | Stardew Valley, 7 Days to Die, inZOI |
| RimWorld | RimWorld |

[Full list with profile slugs, App IDs, and testing status →](https://github.com/pyromeister/Linux-Steam-ModManager/wiki/Supported-Games)

Want a game added? [Open a Game Request](https://github.com/pyromeister/Linux-Steam-ModManager/issues/new?template=game_request.yml)

---

## Custom Game Profiles

Add or override a game without modifying the installation by dropping a JSON profile into:

```text
~/.config/linux-mod-manager/games/<slug>.json
```

[Game Profile Schema →](https://github.com/pyromeister/Linux-Steam-ModManager/wiki/Game-Profile-Schema)

---

## Contributing

Contributions welcome, especially game profiles, engine plugins, testing, packaging, and Steam Deck QA.
Open an issue before starting large changes.

[Project Structure](https://github.com/pyromeister/Linux-Steam-ModManager/wiki/Project-Structure) · [Adding a New Game](https://github.com/pyromeister/Linux-Steam-ModManager/wiki/Adding-a-New-Game) · [Bethesda Engine Internals](https://github.com/pyromeister/Linux-Steam-ModManager/wiki/Bethesda-Engine-Internals)

---

## License

GPL-3.0-or-later — see [LICENSE](LICENSE).

> Built with [Claude Code](https://claude.ai/code).
