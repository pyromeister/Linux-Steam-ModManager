# Troubleshooting

## Logs and bug reports

LSMM writes a rotating log file:

```text
~/.local/state/linux-mod-manager/lsmm.log
```

The Flatpak uses the same path in your home folder.

- *Settings › Diagnostics › Log level* switches between the levels; use **Debug** while you reproduce a problem.
- *Settings › Diagnostics › Export logs* writes one zip with the log files, this session's log, system information, the list of installed mods and (optionally) the Activity list. The Nexus API key and other secrets are never included, and home paths are shortened to `~`. Attach this zip to your [issue](https://github.com/pyromeister/Linux-Steam-ModManager/issues).
- A failed install, update or download has a **Details** button in the **Activity** tab with the log lines of exactly that operation.
- `lsmm qa-report -o report.md` writes the system facts used in the release QA (Steam roots, libraries, games found, tools). It changes nothing.

## Common problems

### “Mod Manager Download” on Nexus does nothing

LSMM is not the `nxm://` handler. Flatpak: reinstalling registers it again. Source install: run `./install-nxm-handler.sh` and restart the browser. If another program claims the links, see [Nexus Mods and Modpacks › NXM links](Nexus-Mods-and-Modpacks#nxm-links-mod-manager-download). As a workaround, copy the link and use *Add Mod › From Nexus Link…*.

### “Download link expired”

Nexus download links are only valid for a while. Click **Mod Manager Download** on Nexus again.

### `.rar` archives fail to install

Install `unrar` (Debian/Ubuntu: *multiverse* / *non-free*; Fedora: RPM Fusion *nonfree*; Arch: `unrar`). `.zip` and `.7z` need no extra tools. The Flatpak brings everything it needs.

### A game is missing from the sidebar

- Only games with a bundled or user profile are listed; see [Supported Games](Supported-Games).
- LSMM only lists games that are installed in one of your Steam libraries. Check *Settings › Steam › Steam root*, or click **Auto-detect**.
- Games on an SD card or second drive need that library to be known to Steam (`libraryfolders.vdf`).

### Paths are wrong (game, Data folder, Proton prefix)

Engine tab › *Installation Paths* › **Edit** overrides the detected paths; *Reset to auto-detected* undoes that. **Verify Paths** shows what is missing.

### BepInEx or RED4ext mods do not load under Proton

The DLL override is missing in the Steam launch options, usually because Steam was running and wrote its old settings back. Close Steam and set it again; see [BepInEx Games › DLL override](BepInEx-Games#dll-override).

### Cyberpunk 2077: scripts or CET mods do not load, game hangs

See [Cyberpunk 2077 › Troubleshooting](Cyberpunk-2077#troubleshooting).

### Script extender does not start (Bethesda)

The script extender needs its launch option in Steam. Engine tab › install the script extender, then copy the shown option into *Steam › game › Properties › General › Launch Options*. Fallout: New Vegas needs GE-Proton for NVSE. Details: [Bethesda Engine Internals](Bethesda-Engine-Internals).

### A Windows mod works except for some textures, meshes or scripts

Linux file names are case-sensitive. LSMM fixes the common folder names (`textures` → `Textures` ...) on install. If a mod still uses a casing LSMM does not know, please [open an issue](https://github.com/pyromeister/Linux-Steam-ModManager/issues) with the mod's name.

### A very large download or archive is refused

LSMM has safety limits against broken downloads and zip bombs: 16 GiB per mod download, 64 GiB unpacked per archive, 200,000 files per archive, and it keeps 512 MiB of free disk space. Normal mods never hit them. `.rar` extraction stops after 30 minutes.

### Self-update says it cannot update

When you run LSMM from a git checkout, **Update & Restart** only fast-forwards. It stops when you have uncommitted changes to tracked files, local commits, or a detached HEAD, and says which. Commit or stash your changes, or update by hand with `git pull`. Flatpak installs update with `flatpak update`.

## Starting over

- Uninstalling a mod restores the files it overwrote.
- To reset LSMM's settings, close it and delete `~/.config/linux-mod-manager/config.json` (you will need to enter the API key again).
- Where everything else is stored, and what is safe to delete: [Managed Directories](Managed-Directories).
