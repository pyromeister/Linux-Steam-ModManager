# Supported Games

Bundled profiles live in `lsmm/games/*.json`. User profiles in `~/.config/linux-mod-manager/games/` can add or override profiles locally.

## Bundled profiles

| Game | Profile | Steam App ID | Engine | Framework | Notes |
|------|---------|-------------|--------|-----------|-------|
| 7 Days to Die | `7days_to_die` | 251570 | ModFolder | — | Native Linux build; installs into `Mods/` |
| Baldur's Gate 3 | `baldurs_gate_3` | 1086940 | BG3 | Script Extender | Beta. Proton or native; `.pak` mods and `modsettings.lsx` load order, see [Baldur's Gate 3](Baldurs-Gate-3) |
| Craftopia | `craftopia` | 1307550 | BepInEx | BepInEx | Proton; `winhttp` DLL override set automatically |
| Cyberpunk 2077 | `cyberpunk_2077` | 1091500 | RED4 | RED4ext | Proton; ArchiveXL, redscript, CET and REDmod routing, see [Cyberpunk 2077](Cyberpunk-2077) |
| Fallout 4 | `fallout4` | 377160 | Bethesda | F4SE | `Data/`, `Plugins.txt`, LOOT |
| Fallout: New Vegas | `falloutnv` | 22380 | Bethesda | NVSE | Tested. Needs **GE-Proton** (stock Proton 9 breaks NVSE injection); `appdata_name: FalloutNV` |
| inZOI | `inzoi` | 2456740 | ModFolder | — | Proton; mods go to `Documents/inZOI/Mods` in the Proton prefix |
| Monster Hunter Wilds | `monster_hunter_wilds` | 2246340 | REFramework | REFramework | Beta. Proton; loose files, scripts and `.pak` mods, see [Monster Hunter Wilds](Monster-Hunter-Wilds) |
| RimWorld | `rimworld` | 294100 | RimWorld | HarmonyRimWorld (status) | Native; `ModsConfig.xml` load order, Harmony status in the Engine tab |
| Skyrim Special Edition | `skyrim_se` | 489830 | Bethesda | SKSE | `Data/`, `Plugins.txt`, LOOT |
| Starfield | `starfield` | 1716740 | Bethesda | SFSE | `Data/`, `Plugins.txt`, LOOT |
| Stardew Valley | `stardew_valley` | 413150 | ModFolder | SMAPI | Native Linux build; SMAPI install from GitHub |
| The Planet Crafter | `planet_crafter` | 1284190 | BepInEx | BepInEx | Proton; `winhttp` DLL override set automatically, see [BepInEx Games](BepInEx-Games) |

## Engine notes

| Engine | Load order | Enable/disable | What it does |
|--------|------------|----------------|--------------|
| `bethesda` | yes (`Plugins.txt`, LOOT) | yes | Manages `Data/` and `Plugins.txt` in the Proton prefix, sets up script extenders and INI settings for loose files. See [Bethesda Engine Internals](Bethesda-Engine-Internals). |
| `bepinex` | — | yes | Installs BepInEx from GitHub, mods into `BepInEx/plugins`. See [BepInEx Games](BepInEx-Games). |
| `red4` | — | yes | Stages each mod and deploys it as hard links at the game root; RED4ext and REDmod support. See [Cyberpunk 2077](Cyberpunk-2077). |
| `bg3` | yes (`modsettings.lsx`) | yes | Installs `.pak` mods, manages the module list, sets up the Script Extender. See [Baldur's Gate 3](Baldurs-Gate-3). |
| `reframework` | — | yes | Installs REFramework, routes `natives/` and `reframework/` files and numbers `.pak` patches. See [Monster Hunter Wilds](Monster-Hunter-Wilds). |
| `modfolder` | — | yes | Installs into a mods folder (`Mods/` or a folder in the Proton *Documents*); SMAPI setup when the profile has `smapi`. |
| `rimworld` | yes (`ModsConfig.xml`) | yes | One folder per mod under `Mods/<packageId>`; Harmony is always loaded first. |

## Community-reported / unprofiled candidates

These games are known candidates but do not currently have bundled profiles. Open an issue or PR if you can verify install paths and mod structure.

| Game | Steam App ID | Nexus Domain | Expected Engine | Notes |
|------|-------------|--------------|----------------|-------|
| Alchemy Factory | 3669570 | `alchemyfactory` | unknown | Unreal Engine, mod structure unknown |
| The Crust | 1465470 | `thecrust` | unknown | Unreal Engine, mod structure unknown |
| Deep Rock Galactic: Survivor | 2321470 | `deeprockgalacticsurvivor` | unknown | Unity, mod structure unknown |
| Factorio | 427520 | `factorio` | custom | Mods in `~/.factorio/mods/`, not game dir — architecture mismatch |
| Into the Dead: Our Darkest Days | 2239710 | `intothedeadourdarkestdays` | unknown | Unity, early access |
| The Last Starship | 1857080 | — | unknown | Not yet on Nexus |
| Little Rocket Lab | 2451100 | `littlerocketlab` | unknown | Unity, mod structure unknown |
| Path of Exile | 238960 | `pathofexile` | unsupported | No official mod support |
| Soulmask | 2646460 | `soulmask` | unknown | Unreal Engine, pak-based mods |
| Soulstone Survivors | 2066020 | `soulstonesurvivors` | unknown | Unity, no BepInEx profile verified |
| Yakuza Kiwami 3 & Dark Ties | 3937550 | `yakuzakiwami3` | unknown | Console port, mod support unclear |

## Requesting a new game

[Open a Game Request](https://github.com/pyromeister/Linux-Steam-ModManager/issues/new?template=game_request.yml) — include the Steam App ID, Nexus domain if known, and how mods are installed for that game.

Or add it yourself: [Game Profile Schema](Game-Profile-Schema) · [Adding a New Game](Adding-a-New-Game)
