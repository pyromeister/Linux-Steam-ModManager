# User Guide

A tour of the LSMM window. For installation see [Installation](Installation).

![LSMM main window](https://raw.githubusercontent.com/pyromeister/Linux-Steam-ModManager/main/docs/screenshots/mods.png)

## First start

LSMM looks for Steam (native, Flatpak or Snap) and reads all your Steam libraries, SD cards under `/run/media` included. If it finds more than one Steam installation, it asks which one to use. You can change it later in *Settings › Steam › Steam root* (**Auto-detect** looks again).

Every supported game you own shows up in the **Games** sidebar on the left. The search field above the list filters it.

- **Add Game** imports a game profile (`.json`) for a game LSMM does not ship, see [Game Profile Schema](Game-Profile-Schema).
- Right-click a game (or press the menu key) to remove a game you added yourself.

## The game header

When you select a game, the header at the top shows:

- the game's Steam artwork, read from your local Steam library. If Steam has none cached, LSMM downloads it once from the Steam CDN and keeps it in `~/.cache/lsmm/art`. Turn that download off with *Settings › Download missing game art*.
- how many mods are installed and enabled,
- the **profile picker** (load a saved profile with one click),
- the framework status, for example “RED4ext installed”,
- **Launch**, which starts the game through Steam.

## Mods tab

The mod list has up to three groups:

| Group | What is in it |
|-------|---------------|
| **Frameworks** | Script extenders, BepInEx, RED4ext, CET and similar. They are always on. |
| **Mods** | Everything you installed with LSMM. The switch enables or disables a mod without uninstalling it. |
| **Found in the game folder** | Mods that were already in the game folder but were not installed by LSMM. |

Each row shows the version, size and **release date** of the mod. The date is the upload date of the file on Nexus Mods when LSMM knows it, otherwise the date the mod was installed. Mods older than two years get an **Old** badge: after a game patch, they are the first suspects.

A yellow line under a mod is a **conflict hint**: the mod overwrites files of another mod, or another mod overwrites its files (“Overwrites 2 files of ArchiveXL”). Hover it to see the files.

The **⋮** menu of a row has *Open on Nexus* (for mods from Nexus) and *Uninstall…*. Uninstalling restores the files the mod had overwritten.

### Search, filters and sorting

- **Search mods** filters by name.
- The chips filter the list: **All**, **On**, **Off**, **Updates** (after an update check), **Old** and **Problems** (mods with conflict hints). Each chip shows how many mods it matches.
- The sort menu sorts by **Name**, **Oldest first** or **Newest first**.

### Several mods at once

- **Enable All** / **Disable All** switch every mod (frameworks stay on).
- **Select** turns on selection mode: tick mods, then **Disable** or **Uninstall…** them together.

### Updates

**Check for Updates** asks Nexus Mods for newer files of every mod that came from Nexus. See [Nexus Mods and Modpacks](Nexus-Mods-and-Modpacks#updates).

## Adding mods

**Add Mod** opens a file picker for `.zip`, `.7z` and `.rar` archives; you can pick several at once. The arrow next to it has *From File…* and *From Nexus Link…* (paste an `nxm://` link).

What happens during an install:

- LSMM detects the archive layout and puts the files where the game expects them.
- Mods with a FOMOD installer show its pages so you can pick options.
- Archives that ship alternative versions in separate folders ask which one to install. The choice is remembered for updates.
- If the mod would overwrite files of another mod, LSMM asks first. Overwritten files are backed up.
- A copy of the archive is kept in the archive cache, see [Managed Directories](Managed-Directories).

## Load Order tab

Only shown for games with a load order: the Bethesda games, RimWorld and Baldur's Gate 3.

- Drag rows to reorder, then click **Save Order**. Unsaved changes are lost when you switch games or close LSMM.
- Bethesda games: **Sort with LOOT** sorts the plugins with [LOOT](https://loot.github.io/). If LOOT is missing, **Install LOOT** installs the LOOT Flatpak from Flathub after you confirm.
- RimWorld: Harmony is always kept at the top.
- Baldur's Gate 3: see [Baldur's Gate 3](Baldurs-Gate-3).

## Profiles tab

![Profiles](https://raw.githubusercontent.com/pyromeister/Linux-Steam-ModManager/main/docs/screenshots/profiles.png)

A profile is a named set of enabled mods plus the load order.

- **New Profile** saves the current state.
- **Load** switches to a profile; mods that are not part of it are disabled.
- **Save** overwrites a profile with the current state, **Rename** and **Delete** do what they say.
- **Import Modpack…** turns a Nexus collection into a profile, and **Install Missing…** installs the mods it still needs. For Bethesda games it also compares your load order with the collection's. See [Nexus Mods and Modpacks](Nexus-Mods-and-Modpacks#modpacks-nexus-collections).

## Engine tab

Everything about the game's mod framework and paths:

- **Framework / Script Extender**: install or update SFSE, SKSE, F4SE, NVSE, BepInEx, SMAPI or RED4ext from their official GitHub releases, and uninstall them again.
- **Steam launch options**: some frameworks need launch options in Steam.
  - BepInEx and RED4ext under Proton need a DLL override. LSMM writes it into Steam itself and keeps your other launch options. See [BepInEx Games](BepInEx-Games#dll-override).
  - Script extenders and SMAPI need a launch command. LSMM shows it so you can paste it into *Steam › game › Properties › General › Launch Options*.
- **Ensure INI Settings** (Bethesda) enables loose files in the game's INI files.
- **Libraries** (RimWorld): whether HarmonyRimWorld is installed, its version, and whether a newer release exists.
- **Installation Paths**: the detected game root, data folder and Proton prefix. **Edit** lets you override them; *Reset to auto-detected* undoes that. **Verify Paths** checks them.

## Activity tab and Downloads button

The **Activity** tab lists every install, uninstall, update and download of this session. Failed entries have a **Details** button with the log lines of that operation; attach them to bug reports.

The **Downloads** button in the header shows the running download, the queue (with **Clear Queue**) and the last installs, from any tab.

## Settings

Open *Settings* from the menu (☰) at the top of the games sidebar.

| Section | Settings |
|---------|----------|
| Application | Version, **Appearance** (Dark, Light, Follow System), **Game colour as accent** (the accent colour follows the game's artwork), **Check for updates on launch**, **Download missing game art** |
| Nexus Mods | API key, link to get a free key |
| Steam | Steam root, **Auto-detect** |
| App Updates | Update check on/off, **Check Now** (with **Update & Restart** for git checkouts) |
| Diagnostics | **Log level**, **Export logs** for bug reports, see [Troubleshooting](Troubleshooting) |

## Steam Deck

LSMM is built for the Deck's 1280×800 screen and works in Desktop Mode. Install the Flatpak there, so nothing in the read-only system has to change. Games on the SD card are found automatically.
