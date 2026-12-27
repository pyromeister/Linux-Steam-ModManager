# Project Structure

```text
Linux-Steam-ModManager/
├── README.md
├── pyproject.toml                  # Package config and version; registers `lsmm` and `lsmm-gui`
├── modlauncher.py                  # CLI entry point for source checkouts (delegates to lsmm.cli)
├── modlauncher-gui.py              # GUI entry point for source checkouts (delegates to lsmm.gui.app)
├── install-nxm-handler.sh          # Registers the nxm:// handler for source installs
├── assets/                         # App icon and style.css (loaded by the GUI)
├── dev-tools/
│   └── screenshots.py              # Renders docs/screenshots/*.png under Xvfb
├── docs/
│   ├── QA.md                       # Manual release QA checklists
│   ├── game-profile-schema.md      # Source of the Game Profile Schema wiki page
│   ├── release-notes-0.5.md        # Release notes for v0.5.0 (used by release.yml)
│   ├── release-notes-1.0.md        # Draft for 1.0
│   └── screenshots/                # README and AppStream screenshots
├── flatpak/                        # Flatpak manifest, .desktop, AppStream metainfo
├── .github/workflows/
│   ├── ci.yml                      # Lint, unit tests, coverage ratchet, GUI tests, Flatpak build
│   └── release.yml                 # GitHub release from a v* tag
├── lsmm/
│   ├── cli.py                      # argparse CLI commands
│   ├── core/                       # Everything without GTK
│   │   ├── config.py               # XDG paths, Steam root/library detection, profiles, overrides
│   │   ├── installer.py            # Archive extraction, structure detection, manifest, cache, backups
│   │   ├── staging.py              # Staging folders, hard-link deploy/undeploy
│   │   ├── fomod.py                # FOMOD installer parser
│   │   ├── conflicts.py            # File conflicts between mods (mod list hints)
│   │   ├── mod_age.py              # Release dates and the "Old" flag
│   │   ├── bulk_toggle.py          # Enable All / Disable All
│   │   ├── profiles.py             # Named mod profiles per game
│   │   ├── plugins.py              # Bethesda Plugins.txt read/write/reorder
│   │   ├── loot.py                 # LOOT detection, sorting and Flatpak install
│   │   ├── script_extender.py      # Script extender install/update/uninstall
│   │   ├── steam_launch.py         # DLL overrides in Steam's localconfig.vdf
│   │   ├── steam_art.py            # Game artwork from the Steam library (+ one-shot CDN fallback)
│   │   ├── accent.py               # Accent colour from game artwork
│   │   ├── proton.py               # Proton detection and launch helpers
│   │   ├── nexus.py                # NXM links, downloads, update checks, collections
│   │   ├── collection_manifest.py  # Plugin order from a collection package, comparison
│   │   ├── net.py                  # Hardened HTTP client (HTTPS, timeouts, size limits)
│   │   ├── limits.py               # Download/extraction/subprocess limits
│   │   ├── safexml.py              # defusedxml-based parsing for mod files
│   │   ├── desktop.py              # Open URIs in the default application
│   │   ├── activity.py             # In-memory activity log of the session
│   │   ├── logsetup.py             # Logging, levels, secret redaction
│   │   ├── diagnostics.py          # "Export logs" zip
│   │   ├── qa_report.py            # `lsmm qa-report`
│   │   ├── updater.py              # Release check against GitHub (debounced)
│   │   ├── larian.py               # Baldur's Gate 3 .pak reader and modsettings.lsx
│   │   ├── github_release.py       # Download a release asset and verify its SHA-256
│   │   ├── selfupdate.py           # Self-update for git checkouts
│   │   ├── utils.py                # available_games(), find_game_by_nexus_domain()
│   │   └── version.py              # Version from pyproject.toml (+ git commit)
│   ├── engines/
│   │   ├── __init__.py             # Engine registry used by CLI and GUI
│   │   ├── base.py                 # BaseEngine interface, capability flags, DLL override logic
│   │   ├── bethesda.py             # Starfield, Skyrim SE, Fallout 4, Fallout NV
│   │   ├── bepinex.py              # Planet Crafter, Craftopia
│   │   ├── red4.py                 # Cyberpunk 2077 (RED4ext, REDmod, routing)
│   │   ├── bg3.py                  # Baldur's Gate 3 (paks, modsettings.lsx, Script Extender)
│   │   ├── reframework.py          # Monster Hunter Wilds (REFramework, pak numbering)
│   │   ├── modfolder.py            # Stardew Valley (SMAPI), 7 Days to Die, inZOI
│   │   └── rimworld.py             # RimWorld ModsConfig.xml, Harmony status
│   ├── games/                      # Bundled game profiles (*.json)
│   └── gui/
│       ├── app.py                  # Adw.Application, single instance, nxm:// command line
│       ├── window.py               # Main window: sidebar, game header, tabs, mod list
│       ├── accent.py               # Applies the per-game accent colour
│       ├── dialogs/                # Settings, API key, first run, Steam path, FOMOD, variants,
│       │                           # conflicts, details, update results, modpack guide, self-update, help
│       ├── handlers/               # games, install, nxm (download queue), modpack, collection,
│       │                           # updates, profiles, load_order, mod_engine, setup, selection, bulk_toggle
│       └── widgets/                # game_hero, mod_row, plugin_row, downloads_button, activity_panel, buttons
└── tests/
    ├── gui/                        # GTK tests under Xvfb (one shared app, see conftest.py)
    └── test_*.py                   # Unit tests for core and engines
```

## Key concepts

**Engines** (`lsmm/engines/`) implement mod installation for a class of games. `BaseEngine` defines the interface and capability flags (`has_load_order`, `has_loot_sort`, `has_script_extender`, `has_activation_toggle`, `supports_staging`); the GUI shows tabs and buttons based on them. Optional hooks such as `mod_conflicts()`, `dependency_status()` and `wine_dll_overrides` add the conflict hints, the Libraries row in the Engine tab and the automatic launch options. New engine classes are registered in `lsmm/engines/__init__.py`.

**Game profiles** (`lsmm/games/*.json`) map a slug to its Steam App ID, install folder, engine, Nexus domain and framework metadata. User profiles in `~/.config/linux-mod-manager/games/` take precedence. See [Game Profile Schema](Game-Profile-Schema).

**Installer and staging** (`lsmm/core/installer.py`, `lsmm/core/staging.py`) handle extraction with size limits, structure detection, case normalization, conflict detection, the per-game manifest, the archive cache, backups and hard-link deployment.

**Nexus** (`lsmm/core/nexus.py`) handles NXM link parsing, download links, MD5 checks, update checks along the author's update chain, and collection imports. Every network path has a guard against repeated requests.

**GUI handlers** (`lsmm/gui/handlers/`) keep long-running or feature-specific logic out of `window.py`. Work runs in worker threads; results go back to GTK through `GLib.idle_add`.

## Development

```bash
python3 -m venv --system-site-packages .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest -m "not gui and not integration and not network and not manual" -q   # fast unit tests
xvfb-run -a .venv/bin/pytest tests/gui    # GUI tests
.venv/bin/flake8 . --max-line-length=120  # lint
```

CI runs lint, the unit tests, a coverage ratchet, the GUI tests under Xvfb and a Flatpak build on every pull request.

For a step-by-step guide to adding a game, see [Adding a New Game](Adding-a-New-Game).
