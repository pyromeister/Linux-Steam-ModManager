# Features

Everything LSMM does, grouped by area. For a walk through the window see the [User Guide](User-Guide); for installation see [Installation](Installation).

## Built around your games
- Games sidebar with each game's Steam artwork, read from your local Steam library (downloaded once and cached only if Steam has none); game header with **Launch** button, profile picker and framework status
- Mod list grouped into Frameworks, Mods and *Found in the game folder*, with on/off switches, search, filter chips (All, On, Off, Updates, Old, Problems) and sorting by name or age
- Release date of each mod and an “Old” badge for mods older than two years: the first suspects when a game patch breaks things
- Conflict hints: a mod that shares files with another one says which (“Overwrites 2 files of ArchiveXL”); the “Problems” filter lists them all
- Downloads button in the header (running download, queue, last installs) and an Activity tab with details for failed operations
- Selection mode for several mods at once, **Enable All** / **Disable All**
- Dark by default, Light or Follow System in *Settings › Appearance*; the accent colour can follow the selected game's artwork

## Installing mods
- Install from `.zip`, `.7z`, and `.rar` archives with automatic structure detection
- **NXM links**: click “Mod Manager Download” on Nexus Mods and LSMM downloads and installs the file; several clicks go into one queue
- FOMOD installer support for multi-choice mods (also for NXM downloads)
- Archives that ship alternative versions in separate folders ask which one to install; the choice is kept for updates
- Conflict check before install; backup + restore of overwritten files on uninstall
- Archive cache for installed mods

## Mod management
- Enable/disable mods without uninstalling
- Drag-and-drop load order for Bethesda games, RimWorld and Baldur's Gate 3
- LOOT sorting for Bethesda games; an **Install LOOT** button sets it up via Flatpak when it is missing
- Named mod profiles (loadouts) per game
- Path overrides for game root, data directory, Proton prefix, and script-extender paths

## Nexus Mods: updates and modpacks
- Requires a free [Nexus API key](https://www.nexusmods.com/users/myaccount?tab=api)
- **Check for Updates** follows Nexus' update chain; **Update All** updates only the mods you tick
- **Modpacks** (Nexus collections): import a collection link as a profile, then install the missing mods. Premium accounts get **Install All**; free accounts get a step-by-step guide that opens each file page and picks up browser downloads from `~/Downloads`
- For Bethesda modpacks, a **Load Order** tab shows which plugins are missing or not where the collection wants them
- Version, file size and release date in the mod list, taken from the update check (no extra Nexus requests)

## Game-specific support
- Bethesda: `Plugins.txt` management and script-extender setup for SFSE, SKSE, F4SE and NVSE
- Cyberpunk 2077: RED4ext setup, routing for ArchiveXL, redscript, Cyber Engine Tweaks and REDmod mods, deployed as hard links that Proton handles reliably
- BepInEx: framework download and setup for Unity games; under Proton LSMM adds the `winhttp` DLL override to the Steam launch options itself (your other options are kept)
- Stardew Valley: SMAPI setup
- RimWorld: native `ModsConfig.xml` load order and a HarmonyRimWorld status row with version check

## Linux / Steam Deck
- Native, Flatpak and Snap Steam detection, multi-library support including SD cards under `/run/media`
- First-run Steam path picker when auto-detection is ambiguous
- Case-sensitivity normalization for mod folders packed on Windows
- Self-update for git checkouts, release checks otherwise, with snooze/disable options
- Log level setting and **Export logs** (a zip for bug reports, secrets removed) in *Settings › Diagnostics*
