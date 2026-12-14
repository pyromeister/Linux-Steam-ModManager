# LSMM 0.5.0: release notes

LSMM 0.5 is the last big step before 1.0. Compared with 0.4.0-alpha it brings
a new interface, modpack and update workflows for Nexus Mods, and a lot of
hardening under the hood. It covers PRs #113 to #182.

## Highlights

**A new interface built around your games**
- Games sidebar with each game's Steam artwork from your local Steam library
  (downloaded once and cached if Steam has none), and a game header with
  Launch button, profile picker and framework status.
- Grouped mod list (Frameworks, Mods, Found in game folder) with switches,
  search, filter chips (On, Off, Old, Problems) and sorting by name or age.
- Release date for every mod, an "Old" badge for mods older than two years,
  and conflict hints that name the mod a file is shared with.
- Downloads button in the header with cancel for running downloads,
  selection mode for several mods at once, Enable All / Disable All.
- Dark by default, with Light and Follow System in Settings › Appearance. The
  accent colour can follow the selected game's artwork.

**Nexus Mods**
- Install modpacks without downloading each mod by hand: Premium accounts get
  "Install All", free accounts a step-by-step guide that picks up browser
  downloads from `~/Downloads`.
- Update All: only real updates (follows Nexus' update chain), only the mods
  you tick, one Nexus page at a time.
- FOMOD installers now also run for NXM downloads, and archives that ship
  alternative versions in separate folders ask which one to install.

**Frameworks and load order**
- BepInEx and RED4ext under Proton: LSMM writes the needed DLL overrides
  (`WINEDLLOVERRIDES`) into the game's Steam launch options itself, keeps
  your other options and a backup of Steam's file (#34).
- "Install LOOT" sets up LOOT via Flatpak when it is missing (#105).
- RimWorld: the Engine tab shows whether HarmonyRimWorld is installed and if
  a newer version exists (#106).

**Cyberpunk 2077**
- Staged mods are deployed as hard links, which Proton handles reliably.
- Unmanaged files are backed up on a confirmed overwrite and restored on
  uninstall; RED4ext entries and symlinked Steam libraries are handled.
- REDmod deploy has a timeout, RED4 downloads are HTTPS only.

**Safety and robustness**
- XML is parsed with defusedxml, downloads are HTTPS only, and download,
  extraction and unrar have size limits.
- Every code path that opens web pages or calls Nexus has a hard guard against
  repeats.
- The mod manifest is split per game (the old file is kept as `.v1.bak`).
- Loading profiles and switching hundreds of mods is much faster.

**Everything else**
- Windows archive paths with backslashes are unpacked into real folders, and
  FOMOD `<folder>` entries install all their files.
- Cyberpunk 2077: Cyber Engine Tweaks leftovers are removed on uninstall or
  disable.
- Configurable log level, secrets redacted from logs, log export.
- `lsmm qa-report` for the release QA checklists.
- Self-update when running from a git checkout (Settings › App Updates or
  `lsmm self-update`), and the real version (with git commit) in Settings.
- Test suite with GUI tests under Xvfb, coverage gate and a Flatpak build in CI.

## Upgrading from 0.4.0-alpha

- The manifest is migrated automatically on first start. The previous file
  stays next to it as `.v1.bak`.
- Cyberpunk 2077 mods that were deployed as symlinks are switched to hard
  links the next time they are enabled.

## Known limitations

- Manual Steam Deck QA (#55, #56) is still open; it is part of the 1.0
  release gate.
- Packaged installs other than Flatpak (AUR and others) come with 1.0.

**Full list of changes:**
https://github.com/pyromeister/Linux-Steam-ModManager/compare/v0.4.0-alpha...v0.5.0
