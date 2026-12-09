# Bethesda Engine Internals

This page explains how LSMM handles Bethesda games on Linux via Proton.

Bundled Bethesda profiles currently include Starfield, Skyrim Special Edition, Fallout 4, and Fallout: New Vegas.

## Why Proton complicates things

Bethesda games run via Proton, so the game executable is a Windows `.exe` launched through Steam's compatibility layer. Script extenders such as SFSE, SKSE, F4SE, and NVSE are also Windows executables and normally need to be launched instead of the base game executable, while still going through Proton.

## The wrapper script approach

`setup-se` generates `se_launch.sh` in the game root. The wrapper receives Steam's `%command%` and swaps the base executable for the configured script extender loader:

```bash
#!/bin/bash
exec "${@/Starfield.exe/sfse_loader.exe}"
```

In the GUI this is the script extender button in the **Engine** tab; it shows the launch option afterwards. Add the generated script to the Steam launch options (*Steam › game › Properties › General › Launch Options*):

```text
"/path/to/se_launch.sh" %command%
```

The concrete loader is profile-driven:

| Game | Loader |
|------|--------|
| Starfield | `sfse_loader.exe` |
| Skyrim Special Edition | `skse64_loader.exe` |
| Fallout 4 | `f4se_loader.exe` |
| Fallout: New Vegas | `nvse_loader.exe` |

The GUI can also download/update supported script extenders when the profile contains GitHub release/tag metadata. Some script extenders still need manual download pages when upstream does not expose suitable binary release assets.

## Load order (`Plugins.txt`)

Bethesda games read `Plugins.txt` to determine which plugins to load and in what order. LSMM reads/writes this file through `lsmm/core/plugins.py` and the Bethesda engine.

Typical Proton path:

```text
<steam-library>/steamapps/compatdata/<app-id>/pfx/drive_c/users/steamuser/AppData/Local/<AppDataName>/Plugins.txt
```

Most profiles use the display name as `<AppDataName>`. Profiles can override it with `appdata_name`; Fallout: New Vegas uses `FalloutNV`.

## LOOT integration

When LOOT is installed and the selected game is in LSMM's LOOT mapping, **Sort with LOOT** in the Load Order tab runs LOOT to sort the plugins. Native LOOT and Flatpak LOOT (`io.github.loot.loot`) are detected both from a host install and from the LSMM Flatpak.

When LOOT is missing, the Load Order tab shows **Install LOOT**. What it does depends on your system:

- **Flatpak available** (also when LSMM runs as a Flatpak): after you confirm, LSMM runs `flatpak install flathub io.github.loot.loot` (at most once per run) and enables sorting when it is done.
- **No Flatpak, but apt, dnf, pacman or zypper**: LSMM shows the commands to install Flatpak, add Flathub and install LOOT, ready to copy.
- **Neither**: the button reads **Get LOOT** and opens the LOOT website.

## INI settings for loose files

Many mods ship loose files instead of `.ba2`/`.bsa` archives. Bethesda games only load those when the game INI allows it. **Ensure INI Settings** in the Engine tab (CLI: `setup-ini`) adds `bInvalidateOlderFiles=1` and an empty `sResourceDataDirsFinal=` to the `[Archive]` section of the game's `Custom.ini` in the Proton prefix (for example `StarfieldCustom.ini`), and leaves the file alone when the setting is already there.

## Linux case-sensitivity fix

Bethesda mod archives are commonly packed on Windows, where paths are case-insensitive. Linux filesystems are case-sensitive, so `interface/` and `Interface/` are different directories. LSMM normalizes known directory names at install time, for example:

- `interface/` → `Interface/`
- `textures/` → `Textures/`
- `meshes/` → `Meshes/`
- `sfse/plugins/` → `SFSE/Plugins/`
- `skse/plugins/` → `SKSE/Plugins/`
- `f4se/plugins/` → `F4SE/Plugins/`

If you encounter a mod that does not work due to a casing mismatch not covered here, please [open an issue](https://github.com/pyromeister/Linux-Steam-ModManager/issues).
