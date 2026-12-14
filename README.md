# Linux Steam ModManager (LSMM)

<p align="center">
  <img src="assets/icon.png" width="96" alt="LSMM Logo"/>
</p>

<p align="center">
  Native Linux mod manager for Steam games — built for the Steam Deck.
</p>

<p align="center">
  <a href="#installation">Install</a> · <a href="https://github.com/pyromeister/Linux-Steam-ModManager/wiki/Features">Features</a> · <a href="https://github.com/pyromeister/Linux-Steam-ModManager/wiki/Supported-Games">Supported Games</a> · <a href="https://github.com/pyromeister/Linux-Steam-ModManager/wiki">Wiki</a> · <a href="https://github.com/pyromeister/Linux-Steam-ModManager/issues">Issues</a>
</p>

<p align="center">
  <a href="docs/promo/lsmm-promo.mp4"><img src="docs/promo/lsmm-promo.gif" width="820" alt="LSMM promo: mod list, profiles, conflict hints and supported frameworks"/></a>
  <br><sub>Click for the full-quality video (MP4, 1080p)</sub>
</p>

> ⚠️ **Alpha software.** Core install/manage flows work for several games, but expect rough edges. Keep backups before using LSMM with large or important mod setups.

LSMM is a native GTK4/libadwaita mod manager for Steam Deck users and Linux gamers who want an alternative to running Vortex or MO2 through Wine. It installs mods from archives or straight from Nexus Mods, switches them on and off, sorts load orders, keeps profiles and backups, and sets up the frameworks a game needs (script extenders, BepInEx, SMAPI, RED4ext).

<p align="center">
  <a href="docs/promo/lsmm-promo.mp4"><img src="docs/promo/lsmm-promo.gif" width="820" alt="LSMM promo: mod list, profiles, conflict hints and supported frameworks"/></a>
  <br><sub>Click for the full-quality video (MP4, 1080p)</sub>
</p>

**Highlights:** one-click **NXM downloads** from Nexus Mods with a download queue and FOMOD support · **update checks** and **modpacks** (Nexus collections) · **conflict hints** and an “Old” badge for mods that may break after a game patch · drag-and-drop **load order** with LOOT for Bethesda games · named **profiles** per game · native, Flatpak and Snap Steam, SD cards included. [All features →](https://github.com/pyromeister/Linux-Steam-ModManager/wiki/Features)

**Supported games:** Starfield, Skyrim Special Edition, Fallout 4, Fallout: New Vegas, Cyberpunk 2077, The Planet Crafter, Craftopia, Stardew Valley, 7 Days to Die, inZOI and RimWorld. [Details →](https://github.com/pyromeister/Linux-Steam-ModManager/wiki/Supported-Games) · [Request a game](https://github.com/pyromeister/Linux-Steam-ModManager/issues/new?template=game_request.yml) · [Add your own profile](https://github.com/pyromeister/Linux-Steam-ModManager/wiki/Game-Profile-Schema)

---

## Installation

**Flatpak** *(Flathub release not published yet)*: take the `lsmm-x86_64.flatpak` bundle from a recent
[CI run on `main`](https://github.com/pyromeister/Linux-Steam-ModManager/actions/workflows/ci.yml?query=branch%3Amain)
and run `flatpak install --user lsmm.flatpak`, or build it yourself with [`flatpak/README.md`](flatpak/README.md).

**From source** (Python 3.10+). Install GTK 4, libadwaita, PyGObject and `unrar`:

```bash
sudo apt install python3-venv python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 unrar   # Ubuntu/Debian (multiverse / non-free)
sudo dnf install python3-gobject gtk4 libadwaita unrar                        # Fedora (RPM Fusion nonfree)
sudo pacman -S python-gobject gtk4 libadwaita unrar                           # Arch
```

Then clone and install into a virtual environment:

```bash
git clone https://github.com/pyromeister/Linux-Steam-ModManager.git
cd Linux-Steam-ModManager
python3 -m venv --system-site-packages .venv
.venv/bin/pip install .
.venv/bin/lsmm-gui
```

A git checkout updates itself from inside the app. Running without installing, optional tools (LOOT, protontricks) and more: [Installation guide](https://github.com/pyromeister/Linux-Steam-ModManager/wiki/Installation).

---

## Getting started

1. **Start LSMM.** It finds your Steam libraries and lists every supported game you own.
2. **Pick a game** and set up its framework with one click in the **Engine** tab.
3. **Add a Nexus API key** in *Settings › Nexus Mods* for NXM downloads, update checks and modpacks. For a source install, run `./install-nxm-handler.sh` once (the Flatpak does this itself).
4. **Add mods** with *Add Mod › From File…* or click “Mod Manager Download” on Nexus.

The [User Guide](https://github.com/pyromeister/Linux-Steam-ModManager/wiki/User-Guide) walks through every tab. Prefer the terminal? See the [CLI Reference](https://github.com/pyromeister/Linux-Steam-ModManager/wiki/CLI-Reference). Something broken? See [Troubleshooting](https://github.com/pyromeister/Linux-Steam-ModManager/wiki/Troubleshooting).

---

## Contributing

Contributions welcome, especially game profiles, engine plugins, testing, packaging, and Steam Deck QA. Open an issue before starting large changes. Start with [Project Structure](https://github.com/pyromeister/Linux-Steam-ModManager/wiki/Project-Structure) and [Adding a New Game](https://github.com/pyromeister/Linux-Steam-ModManager/wiki/Adding-a-New-Game).

## License

GPL-3.0-or-later — see [LICENSE](LICENSE).

> Built with [Claude Code](https://claude.ai/code).
