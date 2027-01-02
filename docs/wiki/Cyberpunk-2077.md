# Cyberpunk 2077

Profile `cyberpunk_2077`, engine `red4`. Cyberpunk runs through Proton; LSMM itself runs natively.

## Frameworks

| Framework | How LSMM handles it |
|-----------|---------------------|
| **RED4ext** | Installed from its [GitHub releases](https://github.com/WopsS/RED4ext) in the **Engine** tab. LSMM adds the DLL overrides it needs (see below). |
| **ArchiveXL, TweakXL, Codeware, redscript, Cyber Engine Tweaks** | Ordinary mods: install them from Nexus like any other mod. They show up under *Frameworks* in the mod list and stay on. |
| **REDmod** | Mods with REDmod metadata (`info.json`) are deployed by running REDmod's `redMod.exe` through `protontricks-launch`. Install `protontricks` for this (native or Flatpak). The deploy has a 20 minute timeout. |

## DLL overrides

RED4ext (and CET) load through proxy DLLs (`version.dll`, `winmm.dll`). Under Proton they are only loaded when Wine prefers the game's copy, so the game needs this in its Steam launch options:

```text
WINEDLLOVERRIDES="version=n,b;winmm=n,b" %command%
```

LSMM writes this into Steam for you when you install RED4ext, merging it with any launch options you already have (`--launcher-skip`, `TZ=UTC`, `gamemoderun` ...). Details and caveats: [BepInEx Games › DLL override](BepInEx-Games#dll-override); it works the same way for Cyberpunk.

## Where mods go

LSMM unpacks each archive into a staging folder (`~/.local/share/lsmm/staging/cyberpunk_2077/<mod>/`), sorts its files into the game's layout, and then deploys them into the game folder:

| Archive content | Destination |
|-----------------|-------------|
| Already structured (`archive/`, `bin/`, `r6/`, `red4ext/`, `mods/`, `engine/`, `tools/`) | as is |
| Loose `.archive` / `.xl` files | `archive/pc/mod/` |
| Loose `.reds` scripts | `r6/scripts/` |
| Loose CET mods (`init.lua`) | `bin/x64/plugins/cyber_engine_tweaks/mods/<mod>/` |
| A REDmod (`info.json` at the top) | `mods/<mod>/` |

Archives that contain the same file in several folders (alternative versions) ask which folder to install.

### Hard links, not symlinks

Deployed files are **hard links** to the staged files (a copy when the game is on a different drive). Symlinks look like Windows reparse points to programs inside Proton: redscript then fails with “Could not load script sources” and CET reports that every Lua mod “failed to load”.

If you installed mods with LSMM before version 0.5, they may still be symlinks. Click **Disable All** and then **Enable All** once to redeploy them as hard links.

### Files that were already there

If a mod would overwrite a file that no installed mod owns (for example something you copied in by hand), LSMM asks first, backs the file up, and puts it back when you uninstall the mod.

If the file belongs to another installed mod and you choose *Install Anyway*, the new mod takes it over. When that takes every file of the older mod (typical for two versions of the same mod), the older one shows as off. To go back, uninstall the newer version and switch the older one on again: LSMM restores it from its stored archive. Mods with a FOMOD installer have to be installed again.

### CET settings and data of removed mods

While the game runs, Cyber Engine Tweaks writes files into each mod's folder (`db.sqlite3`, a log, settings JSON). When you disable or uninstall a CET mod, LSMM moves these files to `~/.local/share/lsmm/mod-data/cyberpunk_2077/cet/<folder>/` and removes the folder, so CET no longer reports the mod as broken. When the mod is enabled or installed again (also on an update), the files are put back and its settings return. Folders left behind by older LSMM versions (no Lua files, no owning mod) are cleared the same way the next time you disable or uninstall a mod.

## Troubleshooting

- **The game hangs on start, Steam shows “Running”.** Disable recently added RED4ext plugins one by one. Release candidates of some plugins (for example `audioware 1.10.1-rc.0`) are known to deadlock the start under Proton 9; use a stable release.
- **CET or redscript mods do not load.** Check the launch options (above) and redeploy old symlinks with *Disable All* / *Enable All*.
- **A Proton log helps with any crash.** Add `PROTON_LOG=1` in front of the launch options; Proton then writes `~/steam-1091500.log`.

More in [Troubleshooting](Troubleshooting).
