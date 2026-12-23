# LSMM 1.0.0: release notes (draft)

> Draft. Nothing is tagged or published yet. The checklist at the end lists
> what still has to happen on release day.

LSMM 1.0 is the first stable release of the native Linux mod manager for Steam
games. Compared with 0.4.0-alpha it brings a new interface, modpack and update
workflows for Nexus Mods, and a lot of hardening under the hood.

## Highlights

**A new interface built around your games**
- Games sidebar with each game's Steam artwork from your local Steam library
  (downloaded once and cached if Steam has none), and a game header with
  Launch button, profile picker and framework status.
- Grouped mod list (Frameworks, Mods, Found in game folder) with switches,
  search, filter chips (On, Off, Old, Problems) and sorting by name or age.
- Release date for every mod, an "Old" badge for mods older than two years,
  and conflict hints that name the mod a file is shared with.
- Downloads button in the header, selection mode for several mods at once,
  Enable All / Disable All.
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
- Configurable log level, secrets redacted from logs, log export.
- `lsmm qa-report` for the release QA checklists.
- Self-update when running from a git checkout.
- Test suite with GUI tests under Xvfb, coverage gate and a Flatpak build in CI.

## Upgrading from 0.4.0-alpha

- The manifest is migrated automatically on first start. The previous file
  stays next to it as `.v1.bak`.
- Cyberpunk 2077 mods that were deployed as symlinks are switched to hard
  links the next time they are enabled.

## Known limitations

- Not yet tested on a real system: archive installs for BepInEx, SMAPI and
  RimWorld, and the log export.
- The automatic DLL overrides (#34), the LOOT install (#105) and the
  Harmony status (#106) still need a live test on a real system.
- Manual Steam Deck QA (#55, #56) is still open.

## Release day checklist

1. Finish the live tests above and the Deck QA.
   Since 0.5.0 already shipped most of the highlights below (see
   `docs/release-notes-0.5.md`), rewrite them as changes since 0.5.0 and
   drop the draft note at the top: `release.yml` publishes this file as
   the release text.
2. Set `version = "1.0.0"` in `pyproject.toml` and `pkgver` in
   `packaging/aur/PKGBUILD`.
3. Remove the "Alpha software" note from `README.md`.
4. Add the release to `flatpak/io.github.pyromeister.lsmm.metainfo.xml`
   (newest first, date of the tag):

   ```xml
   <release version="1.0.0" date="YYYY-MM-DD">
     <description>
       <p>First stable release: new interface built around your games, modpack
       install and Update All for Nexus Mods, release dates and conflict hints
       in the mod list, safer downloads and archive handling.</p>
     </description>
   </release>
   ```

5. Point the metainfo screenshot URLs at the tag instead of `main`.
6. Tag `v1.0.0` and push the tag; the release workflow creates the GitHub
   release. Paste the Highlights above into it.
7. Flathub: change the `lsmm` module source in the manifest to the tagged
   archive (see `flatpak/README.md`) and open the submission PR.
8. AUR: publish the `PKGBUILD` as described in `packaging/aur/README.md`.
