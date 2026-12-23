# Monster Hunter Wilds

Engine `reframework`, for RE Engine games modded with [REFramework](https://github.com/praydog/REFramework). Bundled: Monster Hunter Wilds. This support is new (beta): please [report](https://github.com/pyromeister/Linux-Steam-ModManager/issues) mods that end up in the wrong place.

## Setting up REFramework

Open the game's **Engine** tab and install REFramework. LSMM downloads the newest `MHWILDS.zip` from the [nightly builds](https://github.com/praydog/REFramework-nightly/releases), checks its SHA-256 against GitHub and copies only `dinput8.dll` into the game folder. The other files in the archive are for VR.

Under Proton the DLL needs the launch option `WINEDLLOVERRIDES="dinput8=n,b" %command%`. LSMM writes it into Steam itself, the same way as for [BepInEx Games](BepInEx-Games#dll-override).

Game updates often break REFramework until a new build is out. If the game no longer starts after an update, reinstall REFramework in the Engine tab, or uninstall it there.

## Where mods go

| In the archive | Installed to |
|---|---|
| `natives/…` or `STM/…` | `natives/STM/…` |
| `reframework/…`, `autorun/…`, `plugins/…` | `reframework/…` |
| a single `.lua` file | `reframework/autorun/` |
| `.pak` files | the game folder, renamed to the next free patch number |

Archives made for Fluffy Mod Manager work too. If one contains several option folders, LSMM asks which one to install; combining several options of one archive is not supported.

### Loose files

REFramework only loads files from `natives/` when its loose file loader is on. In the game press **Insert**, open *LooseFileLoader*, tick *Enable Loose File Loader* and restart the game. The check in the Engine tab warns you when it is off.

### Pak files

The game loads `re_chunk_000.pak.sub_000.pak.patch_NNN.pak` files with continuous numbers. LSMM numbers the paks of all active mods right behind the game's own patches and closes gaps when you disable one, so you never rename them yourself. Mods installed later get higher numbers.

A game update can add a patch file with a number a mod was using. LSMM notices this: the mod shows as off. Turn it on again and it moves behind the new patch. The game's file is never overwritten or deleted.

## Shared files

When two active mods contain the same loose file, the one installed or enabled last wins. Disabling it gives the other mod its file back. Settings that scripts save in `reframework/data/` are never overwritten.
