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

<p align="center">
  <a href="docs/promo/lsmm-promo.mp4"><img src="docs/promo/lsmm-promo.gif" width="820" alt="LSMM promo: mod list, profiles, conflict hints and supported frameworks"/></a>
  <br><sub>Click for the full-quality video (MP4, 1080p)</sub>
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

**Built around your games**
- Games sidebar with each game's Steam artwork, read from your local Steam library (downloaded once and cached only if Steam has none); game header with **Launch** button, profile picker and framework status
- Mod list grouped into Frameworks, Mods and *Found in the game folder*, with on/off switches, search, filter chips (All, On, Off, Updates, Old, Problems) and sorting by name or age
- Release date of each mod and an “Old” badge for mods older than two years: the first suspects when a game patch breaks things
- Conflict hints: a mod that shares files with another one says which (“Overwrites 2 files of ArchiveXL”); the “Problems” filter lists them all
- Downloads button in the header (running download, queue, last installs) and an Activity tab with details for failed operations
- Selection mode for several mods at once, **Enable All** / **Disable All**
- Dark by default, Light or Follow System in *Settings › Appearance*; the accent colour can follow the selected game's artwork

**Installation**
- Install from `.zip`, `.7z`, and `.rar` archives with automatic structure detection
- **NXM links**: click “Mod Manager Download” on Nexus Mods and LSMM downloads and installs the file; several clicks go into one queue
- FOMOD installer support for multi-choice mods (also for NXM downloads)
- Archives that ship alternative versions in separate folders ask which one to install; the choice is kept for updates
- Conflict check before install; backup + restore of overwritten files on uninstall
- Archive cache for installed mods

**Mod management**
- Enable/disable mods without uninstalling
- Drag-and-drop load order for Bethesda games and RimWorld
- LOOT sorting for Bethesda games; an **Install LOOT** button sets it up via Flatpak when it is missing
- Named mod profiles (loadouts) per game
- Path overrides for game root, data directory, Proton prefix, and script-extender paths

**Nexus Mods: updates and modpacks**
- Requires a free [Nexus API key](https://www.nexusmods.com/users/myaccount?tab=api)
- **Check for Updates** follows Nexus' update chain; **Update All** updates only the mods you tick
- **Modpacks** (Nexus collections): import a collection link as a profile, then install the missing mods. Premium accounts get **Install All**; free accounts get a step-by-step guide that opens each file page and picks up browser downloads from `~/Downloads`
- Version, file size and release date in the mod list, taken from the update check (no extra Nexus requests)

**Game-specific support**
- Bethesda: `Plugins.txt` management and script-extender setup for SFSE, SKSE, F4SE and NVSE
- Cyberpunk 2077: RED4ext setup, routing for ArchiveXL, redscript, Cyber Engine Tweaks and REDmod mods, deployed as hard links that Proton handles reliably
- BepInEx: framework download and setup for Unity games; under Proton LSMM adds the `winhttp` DLL override to the Steam launch options itself (your other options are kept)
- Stardew Valley: SMAPI setup
- RimWorld: native `ModsConfig.xml` load order and a HarmonyRimWorld status row with version check

**Linux / Steam Deck**
- Native, Flatpak and Snap Steam detection, multi-library support including SD cards under `/run/media`
- First-run Steam path picker when auto-detection is ambiguous
- Case-sensitivity normalization for mod folders packed on Windows
- Self-update for git checkouts, release checks otherwise, with snooze/disable options
- Log level setting and **Export logs** (a zip for bug reports, secrets removed) in *Settings › Diagnostics*

---

## Installation

**Option A — Flatpak** *(Flathub release not published yet)*

Build it locally as described in [`flatpak/README.md`](flatpak/README.md), or
take the `lsmm-x86_64.flatpak` bundle from the artifacts of a recent
[CI run on `main`](https://github.com/pyromeister/Linux-Steam-ModManager/actions/workflows/ci.yml?query=branch%3Amain)
and install it with `flatpak install --user lsmm.flatpak`. The Flatpak
registers the `nxm://` handler itself.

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

## Getting started

1. **Start LSMM** (`lsmm-gui`, the Flatpak, or `python3 modlauncher-gui.py`).
   It finds your Steam libraries and lists every supported game you own.
   If it finds more than one Steam installation, it asks which one to use.
2. **Pick a game** in the sidebar and open the **Engine** tab. Set up the
   framework the game needs (script extender, BepInEx, SMAPI or RED4ext) with
   one click.
3. **Add a Nexus API key** in *Settings › Nexus Mods* to use NXM downloads,
   update checks and modpacks.
4. **Register the NXM handler** so “Mod Manager Download” on Nexus opens LSMM.
   The Flatpak does this itself; for a source install run
   `./install-nxm-handler.sh` once and restart your browser.
5. **Add mods** with *Add Mod › From File…* (several archives at once) or
   straight from Nexus.

The [User Guide](https://github.com/pyromeister/Linux-Steam-ModManager/wiki/User-Guide)
in the wiki walks through every tab.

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

| Engine | Bundled games | Framework LSMM sets up |
|--------|---------------|------------------------|
| Bethesda | Starfield, Skyrim Special Edition, Fallout 4, Fallout: New Vegas | SFSE, SKSE, F4SE, NVSE |
| BepInEx | The Planet Crafter, Craftopia | BepInEx (+ `winhttp` override under Proton) |
| RED4 | Cyberpunk 2077 | RED4ext (+ DLL overrides under Proton) |
| ModFolder | Stardew Valley, 7 Days to Die, inZOI | SMAPI (Stardew Valley) |
| RimWorld | RimWorld | HarmonyRimWorld status check |

[Full list with profile slugs, App IDs, frameworks and testing status →](https://github.com/pyromeister/Linux-Steam-ModManager/wiki/Supported-Games)

Want a game added? [Open a Game Request](https://github.com/pyromeister/Linux-Steam-ModManager/issues/new?template=game_request.yml)

---

## Custom Game Profiles

Add or override a game without modifying the installation by dropping a JSON profile into:

```text
~/.config/linux-mod-manager/games/<slug>.json
```

[Game Profile Schema →](https://github.com/pyromeister/Linux-Steam-ModManager/wiki/Game-Profile-Schema)

---

## Documentation

The [wiki](https://github.com/pyromeister/Linux-Steam-ModManager/wiki) has the details:

- [User Guide](https://github.com/pyromeister/Linux-Steam-ModManager/wiki/User-Guide) · [Nexus Mods and Modpacks](https://github.com/pyromeister/Linux-Steam-ModManager/wiki/Nexus-Mods-and-Modpacks) · [Troubleshooting](https://github.com/pyromeister/Linux-Steam-ModManager/wiki/Troubleshooting)
- Game notes: [Cyberpunk 2077](https://github.com/pyromeister/Linux-Steam-ModManager/wiki/Cyberpunk-2077) · [BepInEx Games](https://github.com/pyromeister/Linux-Steam-ModManager/wiki/BepInEx-Games) · [Bethesda Engine Internals](https://github.com/pyromeister/Linux-Steam-ModManager/wiki/Bethesda-Engine-Internals)
- Reference: [CLI Reference](https://github.com/pyromeister/Linux-Steam-ModManager/wiki/CLI-Reference) · [Managed Directories](https://github.com/pyromeister/Linux-Steam-ModManager/wiki/Managed-Directories) · [Game Profile Schema](https://github.com/pyromeister/Linux-Steam-ModManager/wiki/Game-Profile-Schema)

---

## Contributing

Contributions welcome, especially game profiles, engine plugins, testing, packaging, and Steam Deck QA.
Open an issue before starting large changes.

[Project Structure](https://github.com/pyromeister/Linux-Steam-ModManager/wiki/Project-Structure) · [Adding a New Game](https://github.com/pyromeister/Linux-Steam-ModManager/wiki/Adding-a-New-Game) · [Bethesda Engine Internals](https://github.com/pyromeister/Linux-Steam-ModManager/wiki/Bethesda-Engine-Internals)

---

## License

GPL-3.0-or-later — see [LICENSE](LICENSE).

> Built with [Claude Code](https://claude.ai/code).
