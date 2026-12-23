# Baldur's Gate 3

Engine `bg3`. This support is new (beta): please [report](https://github.com/pyromeister/Linux-Steam-ModManager/issues) mods that do not work.

**Start the game once** up to the main menu before you install mods. It creates `modsettings.lsx`, the list of active mods. Close the game while you change mods in LSMM.

## What is supported

- Mods that ship `.pak` files. LSMM puts them into the `Mods` folder of the game's data directory and adds them to `modsettings.lsx`.
- Paks that only replace game files and declare no module. They need no entry and are active while they are in the folder.
- Archives with alternative versions in separate folders: LSMM asks which one to install.
- Paks you or the in-game mod manager put into the folder. They are listed too and can be switched on and off.

Not supported: mods with loose files for the game's `Data` or `bin` folder.

## Load order

The **Load Order** tab shows the modules in the order the game loads them. Drag rows and click **Save Order**. A library is placed in front of the mods that need it when you enable it. The check in the Engine tab tells you when a mod needs others that are not installed.

LSMM only changes the entries of the mods you switch or sort. The game's own entry always stays first, and the previous file is kept as `modsettings.lsx.lsmm-bak`. If the mods are off after a game update, the game has reset the file: enable them again or load a profile.

## Script Extender

Many mods need the [Script Extender](https://github.com/Norbyte/bg3se) (BG3SE). Install it in the **Engine** tab: LSMM downloads the launcher from GitHub, checks its SHA-256 when GitHub publishes one, and copies `DWrite.dll` into the game's `bin` folder. It updates itself when the game starts.

Under Proton it needs the launch option `WINEDLLOVERRIDES="DWrite=n,b" %command%`. LSMM writes it into Steam itself, the same way as for [BepInEx Games](BepInEx-Games#dll-override).

## Proton and the native Steam Deck version

| Version | Data directory |
|---|---|
| Proton | `<Steam library>/steamapps/compatdata/1086940/pfx/drive_c/users/steamuser/AppData/Local/Larian Studios/Baldur's Gate 3/` |
| Native (Steam Deck) | `~/.local/share/Larian Studios/Baldur's Gate 3/` |

LSMM uses the native folder when the game's `bin` folder contains no Windows program. You can set another *Data dir* with **Edit Paths** in the Engine tab. The Script Extender needs the Proton version: in Steam open *Properties › Compatibility* and force a Proton version.
