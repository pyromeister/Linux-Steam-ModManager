# BepInEx Games

Engine `bepinex`, for Unity games modded with [BepInEx](https://github.com/BepInEx/BepInEx). Bundled: The Planet Crafter, Craftopia. Other Unity games can be added with a [user profile](Adding-a-New-Game).

## Setting up BepInEx

Open the game's **Engine** tab and install BepInEx. LSMM downloads the latest release from GitHub and unpacks it into the game folder.

- **Proton games** (`"proton": true` in the profile) get the Windows build (`win_x64`), which loads through a `winhttp.dll` proxy.
- **Native Linux games** get the Linux build. It starts through `run_bepinex.sh`; LSMM shows the launch option `"<game>/run_bepinex.sh" %command%` for you to copy into Steam.

Mods are installed into `BepInEx/plugins/`. Disabling a mod takes its files out of the game folder; enabling it puts them back.

## DLL override

Under Proton, Wine uses its own `winhttp.dll` unless told otherwise, and BepInEx never loads. The game needs this launch option:

```text
WINEDLLOVERRIDES="winhttp=n,b" %command%
```

**LSMM sets it for you.** After installing BepInEx, LSMM writes the override into Steam's `localconfig.vdf` for every Steam user on the machine that has the game:

- your other launch options stay as they are; an existing `WINEDLLOVERRIDES` is extended, not replaced,
- the assignment goes first, so wrappers like `gamemoderun` keep working,
- the write is atomic and the previous file is kept as `localconfig.vdf.lsmm-bak` next to it,
- nothing is written when the options are already right,
- uninstalling BepInEx removes the override again.

**Close Steam first.** Steam keeps `localconfig.vdf` in memory and writes it back when it exits, which can undo the change. LSMM warns you when Steam is running; in that case restart Steam and check *Steam › game › Properties › General › Launch Options*, or click **Reinstall BepInEx** in the Engine tab after Steam has exited: when BepInEx is up to date, that button only sets the launch options again and shows them.

If LSMM cannot write the file (Steam not found, the game was never started from Steam), it shows the option so you can paste it yourself.

The same mechanism sets `version` and `winmm` for RED4ext in [Cyberpunk 2077](Cyberpunk-2077).

## Checking that it works

After the first start with BepInEx there is a `BepInEx/LogOutput.log` in the game folder. If it is missing, the DLL override is not active: check the launch options in Steam.
