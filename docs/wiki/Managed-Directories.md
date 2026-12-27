# Managed Directories

LSMM keeps its own files in XDG-style folders in your home directory. The Flatpak has access to your home folder and uses the same paths, except for the art cache (see below).

## Config: `~/.config/linux-mod-manager/`

```text
~/.config/linux-mod-manager/
├── config.json             ← settings, Nexus API key, path overrides
├── games/                  ← your own game profiles (optional)
│   └── mygame.json
└── profiles/               ← saved mod profiles and imported modpacks, one file per game
    └── cyberpunk_2077.json
```

`config.json` is written when you change something in the GUI: Steam root, Nexus API key, appearance (`appearance`, `game_accent`), update checks (`check_updates_on_launch`, `update_snooze`), art download (`download_game_art`), log level (`log_level`), and the path overrides from the Engine tab (`path_overrides`). It is written with mode `0600` because it holds the Nexus API key.

`games/` is checked before the bundled profiles, so you can add a game or override a bundled one without changing the installation. **Add Game** in the sidebar copies a profile here. See [Game Profile Schema](Game-Profile-Schema).

`profiles/<game>.json` holds the named profiles of a game (enabled mods + load order) and which one is active. An imported modpack also keeps its collection ID, mod list and, for Bethesda games, the collection's plugin order.

## Data: `~/.local/share/linux-mod-manager/`

```text
~/.local/share/linux-mod-manager/
├── installed_mods.json     ← manifest: installed mods per game and the files they own
├── installed_mods.json.v1.bak   ← old manifest, kept after the migration to format 2
├── archives/
│   └── <game>/             ← cached copy of every installed archive
└── backups/
    └── <game>/
        └── <mod>/          ← game files this mod overwrote, restored on uninstall
```

### Manifest

The manifest records every installed mod: its files, version, Nexus IDs, release date and install choices (FOMOD options, archive variant). Since LSMM 0.5 it is split by game (format 2). The first start of 0.5 migrates the old file and keeps it as `installed_mods.json.v1.bak`. Writes are atomic, so a crash never leaves a half-written manifest.

### Archive cache

When you install a mod, LSMM keeps a copy of the archive. You can move or delete the original download. Deleting entries in `archives/` frees disk space; LSMM then cannot reinstall that mod without downloading it again.

### Backups

Before a mod overwrites a file, LSMM backs the original up and restores it when the mod is uninstalled. Do not delete `backups/` while mods are installed: LSMM would no longer be able to restore those files.

## Staging: `~/.local/share/lsmm/staging/`

```text
~/.local/share/lsmm/staging/
└── <game>/
    └── <mod>/              ← unpacked mod in the game's layout
```

LSMM unpacks each mod here first and deploys it into the game folder as hard links (a copy when the game is on another drive). Disabling a staged mod removes its files from the game folder; the staged copy stays, so enabling it again is quick. Mods installed by older versions without staging are disabled by renaming instead. Hard links share disk space with the staged file, so a mod does not take up space twice.

## Cache: `~/.cache/lsmm/art/`

Steam artwork that was not in your local Steam library and had to be downloaded once (`$XDG_CACHE_HOME/lsmm/art`; in the Flatpak `~/.var/app/io.github.pyromeister.lsmm/cache/lsmm/art`). Safe to delete. Artwork from your Steam library is read in place and never copied.

## State and logs: `~/.local/state/linux-mod-manager/`

```text
~/.local/state/linux-mod-manager/
├── lsmm.log                ← rotating log (about 2 MB, three old files kept)
└── update_check.json       ← time and result of the last LSMM release check
```

## Files LSMM changes outside its own folders

| File | When |
|------|------|
| Files in the game folder | Installing, enabling, disabling and uninstalling mods; framework setup |
| `Plugins.txt` in the game's Proton prefix | Bethesda load order |
| `ModsConfig.xml` in RimWorld's config folder | RimWorld load order and activation |
| `Mods/` and `modsettings.lsx` in Baldur's Gate 3's data directory | Mods, load order and activation. The previous `modsettings.lsx` is kept as `modsettings.lsx.lsmm-bak`. |
| Game INI files | *Ensure INI Settings* (Bethesda) |
| `<Steam>/userdata/<user>/config/localconfig.vdf` | DLL overrides in the launch options for BepInEx, RED4ext, REFramework and the BG3 Script Extender under Proton. The previous version is kept as `localconfig.vdf.lsmm-bak`. |
| `~/.local/share/applications/linux-mod-manager.desktop` | `install-nxm-handler.sh` (source installs only) |
