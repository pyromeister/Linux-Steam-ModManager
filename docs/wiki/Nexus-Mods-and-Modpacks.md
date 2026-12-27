# Nexus Mods and Modpacks

LSMM talks to [Nexus Mods](https://www.nexusmods.com/) for downloads, update checks and modpacks (Nexus “collections”). Installing archives from disk works without any of this.

## API key

Nexus needs a personal API key. A free account is enough.

1. Open [nexusmods.com › Account › API Keys](https://www.nexusmods.com/users/myaccount?tab=api) (*Settings › Nexus Mods › Get a free API key* opens the page).
2. Copy the key at the bottom (“Personal API Key”).
3. Paste it in *Settings › Nexus Mods › API Key* and click **Save**.

The key is stored in `~/.config/linux-mod-manager/config.json` with permissions `0600` and is never written to logs or log exports.

## NXM links (“Mod Manager Download”)

On a Nexus mod page, **Mod Manager Download** opens an `nxm://` link. For your browser to hand it to LSMM, LSMM must be the handler for `nxm://`:

- **Flatpak**: registered automatically on install.
- **From source**: run `./install-nxm-handler.sh` in the checkout once, then restart the browser. It writes `~/.local/share/applications/linux-mod-manager.desktop`, makes it the default for `x-scheme-handler/nxm`, and also registers it for KDE Plasma.

If another program (for example Vortex in Proton) also claims `nxm://`, make LSMM the default again:

```bash
# Flatpak
xdg-mime default io.github.pyromeister.lsmm.desktop x-scheme-handler/nxm
# source install
xdg-mime default linux-mod-manager.desktop x-scheme-handler/nxm
```

When LSMM is already running, the link goes to the open window. You can also paste a link with *Add Mod › From Nexus Link…*.

### The download queue

Every download goes through one queue. Clicking several “Mod Manager Download” buttons in a row is fine: LSMM downloads and installs them one after another and never asks two install questions at once. The **Downloads** button in the header shows the running download, the waiting ones (**Clear Queue** drops them) and the last installs.

LSMM finds the game from the link's Nexus domain. Downloads are checked against Nexus' MD5 checksum. Download links expire after a while; LSMM tells you when a link has expired, then click the button on Nexus again.

## Updates

**Check for Updates** in the Mods tab checks every mod that came from Nexus (via an `nxm://` link, a modpack, or an archive LSMM matched on Nexus by its checksum). It follows the update chain the mod author set on Nexus, so it suggests the real successor of your file and not just any newer file.

The result window lists the available updates with their changelogs. Tick the mods you want and click **Update N Mods**, or update one mod at a time.

- **Premium** accounts: the updates are downloaded directly.
- **Free** accounts: Nexus requires one click on its website per file. LSMM opens the right file page, you click **Mod Manager Download**, the update is installed, and LSMM opens the next page.

The same check also saves each mod's upload date, which the mod list shows as the release date. No extra requests are made for it.

## Modpacks (Nexus collections)

A modpack is a Nexus collection imported as a [profile](User-Guide#profiles-tab).

1. Open the **Profiles** tab and click **Import Modpack…**.
2. Paste the collection's address, for example `https://www.nexusmods.com/games/cyberpunk2077/collections/abcdef`.
3. LSMM reads the collection's mod list and saves it as a profile.
4. Click **Install Missing…** on that profile. The window lists the mods you do not have yet (optional mods are marked).

Then:

- **Install All** (Premium): all missing files go into the download queue.
- **Step by Step** (free accounts): a small guide window opens the file page of the first missing mod. Click **Mod Manager Download** on Nexus; as soon as the mod is installed, the guide opens the next one.
  - **Skip** leaves a mod for later, **Open Again** reopens the page (for example after logging in to Nexus), **Stop** ends the guide.
  - If your browser saves the file to `~/Downloads` instead of opening the `nxm://` link (for example with “Manual Download”), LSMM picks the archive up from there.

### Plugin load order (Bethesda games)

For games with a `Plugins.txt`, the **Install Missing…** window has a second tab, **Load Order**. It compares your plugins with the order in the collection:

- **Wrong position**: the plugin is installed but has to move. The row names the plugin it should load after, and its expected and current position among the collection's plugins.
- **Missing**: the collection expects the plugin, but it is not installed.
- **Correct**: everything else. Plugins that are not part of the collection do not count.

The tab only shows differences, it changes nothing. Reorder plugins in the Load Order tab of the main window. LOOT may sort plugins differently on purpose.

LSMM reads the order from the collection package when you import the modpack. If that did not work, **Get Load Order** in the tab tries again, once per click. Nexus may refuse the package to free accounts; the import and the mod list work without it. Modpacks imported before this feature need to be imported again.

LSMM never downloads files for free accounts without your click on the website: that is a Nexus rule.

## Privacy and limits

- LSMM only contacts Nexus for what you start: a download, an update check, a modpack import. There are no background requests.
- Every code path that calls Nexus or opens a web page has a guard against repeats, so an error can never turn into a request loop.
- Downloads are HTTPS only and have size limits; see [Troubleshooting](Troubleshooting) if a large file is refused.
