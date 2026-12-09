# CLI Reference

LSMM includes a command-line interface for scripting and power users.

```bash
lsmm [--game <profile>] <command> [args]
# or from a source checkout without installing:
python3 modlauncher.py [--game <profile>] <command> [args]
```

## Global flags

| Flag | Default | Description |
|------|---------|-------------|
| `--game <profile>` | `starfield` | Game profile slug, e.g. `starfield`, `skyrim_se`, `cyberpunk_2077` (see `lsmm games`) |
| `--version` | | Print the LSMM version (with the git commit for checkouts) and exit |

## Commands

### `games`
List available game profiles. Bundled profiles are always shown; user profiles from `~/.config/linux-mod-manager/games/` are included when present.

```bash
lsmm games
```

### `check`
Verify configured paths for a game.

```bash
lsmm --game starfield check
```

### `list`
List installed mods and current load order when the engine supports load order.

```bash
lsmm --game starfield list
```

### `install <archive> [name] [--variant FOLDER]`
Install a mod from a `.zip`, `.7z` or `.rar` archive. Optional custom name overrides the archive filename.

```bash
lsmm --game starfield install ~/Downloads/SomeMod.zip
lsmm --game starfield install ~/Downloads/SomeMod.zip MyModName
```

Some archives ship alternative versions in separate folders. The GUI asks which one to install; on the command line LSMM lists the folders and exits, and you pick one with `--variant`:

```bash
lsmm --game cyberpunk_2077 install ~/Downloads/Mod.zip --variant "Option A"
```

FOMOD installer pages are a GUI feature.

### `uninstall <name>`
Remove a mod and restore any files it overwrote where backups are available.

```bash
lsmm --game starfield uninstall MyModName
```

### `enable <name>` / `disable <name>`
Toggle a mod without removing it.

```bash
lsmm --game starfield enable MyModName
lsmm --game starfield disable MyModName
```

### `order [mod_name position]`
Show the current load order, or move a mod/plugin to a specific 0-based position.

```bash
lsmm --game starfield order
lsmm --game starfield order MyPlugin.esm 2
```

If the selected engine has no load-order support, LSMM prints a message and exits without changing anything.

### `setup-se`
Set up the script extender for games whose profile defines one.

```bash
lsmm --game starfield setup-se
```

### `setup-ini`
Create or update game INI files required for modding, e.g. loose-file loading for Bethesda games.

```bash
lsmm --game starfield setup-ini
```

### `qa-report [-o FILE] [--format md|json]`
Collect the system facts for the release QA checklists: LSMM and OS versions, Steam roots and libraries, the games found and the optional tools. Read-only: nothing is changed. The format follows the file extension unless `--format` is given.

```bash
lsmm qa-report -o qa-report.md
lsmm qa-report --format json
```

### `self-update [--check]`
Update LSMM itself. For a git checkout, this fast-forwards the current branch, reinstalls the Python dependencies when they changed (inside a venv) and stops with an explanation if you have uncommitted changes or local commits. Flatpak installs say to use `flatpak update`; other installs point to the release page. `--check` only reports whether an update exists.

```bash
lsmm self-update --check
lsmm self-update
```

## Common examples

```bash
lsmm games
lsmm --game skyrim_se check
lsmm --game falloutnv list
lsmm --game stardew_valley install ~/Downloads/SomeStardewMod.zip
lsmm --game rimworld order
```

NXM links, update checks and modpacks are GUI features; see [Nexus Mods and Modpacks](Nexus-Mods-and-Modpacks).
