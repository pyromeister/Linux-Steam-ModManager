# Adding a New Game

There are two ways to add a game: **user profile** (no code, no PR) or **bundled profile** (contribute to the repo).

---

## Option A — User profile (no installation change)

Drop a JSON file into:

```text
~/.config/linux-mod-manager/games/<slug>.json
```

LSMM picks it up on next launch. You can also click **Add Game** at the bottom of the games sidebar and pick the file: LSMM copies it there for you. User profiles take precedence over bundled profiles and are the recommended way to test a new game before opening a PR.

Full field reference: [Game Profile Schema](Game-Profile-Schema)

---

## Option B — Bundled profile (PR to the repo)

### 1. Create a game profile JSON

Add `lsmm/games/<yourgame>.json`. Steam library detection is based on `steam_app_id`; the profile only needs the folder name inside `steamapps/common/`.

```json
{
  "name": "Your Game",
  "steam_app_id": "123456",
  "engine": "modfolder",
  "game_exe": "YourGame.x86_64",
  "install_subdir": "Your Game",
  "nexus_domain": "yourgame",
  "modfolder": {
    "mods_dir": "Mods"
  }
}
```

See [Game Profile Schema](Game-Profile-Schema) for all fields, including `script_extender`, `modfolder`, `smapi`, and `bepinex`.

### 2. Pick or create an engine

If the game uses the same mod format as an existing engine, reuse it by setting `"engine"` accordingly:

| Engine | Use for |
|--------|---------|
| `bethesda` | Games with a `Data/` folder and `Plugins.txt` |
| `modfolder` | Games with a dedicated mods folder such as `Mods/` |
| `bepinex` | Unity games using BepInEx |
| `rimworld` | RimWorld, including `ModsConfig.xml` |
| `red4` | Cyberpunk 2077 (REDengine 4 layout, RED4ext, REDmod) |
| `reframework` | RE Engine games using REFramework and `patch_NNN.pak` files |
| `bg3` | Baldur's Gate 3 (`modsettings.lsx`, Script Extender) |

Unity games with BepInEx usually only need a profile with `"engine": "bepinex"` and `"proton": true` for the Windows build; LSMM then also sets the `winhttp` DLL override (see [BepInEx Games](BepInEx-Games)). Games that read mods from the Windows *Documents* folder can use `modfolder` with `proton_documents`.

If no engine fits, create `lsmm/engines/<yourgame>.py`:

```python
from lsmm.engines.base import BaseEngine

class YourGameEngine(BaseEngine):
    has_load_order = False
    has_script_extender = False
    has_activation_toggle = True    # implement enable_mod / disable_mod
    supports_staging = True         # install() then also accepts staging=True

    def install(self, archive_path, mod_name=None, force=False,
                nexus_meta=None, fomod_files=None, staging=False):
        ...

    def uninstall(self, mod_name):
        ...

    def list_mods(self):
        ...
```

Optional hooks the GUI uses when an engine provides them:

| Hook | Used for |
|------|----------|
| `mod_conflicts()` | Conflict hints and the *Problems* filter. The default reads the manifest. |
| `wine_dll_overrides = ("dll", ...)` | DLLs that need `n,b` overrides under Proton; LSMM writes them into the Steam launch options. |
| `dependency_status()` | Rows in the *Libraries* group of the Engine tab (see RimWorld's Harmony status). |
| `get_load_order()` / `set_load_order()` / `move_mod()` | Load Order tab, with `has_load_order = True`. |

### 3. Register the engine

Register new engine classes in `lsmm/engines/__init__.py`:

```python
from lsmm.engines.yourgame import YourGameEngine

_REGISTRY: dict[str, type] = {
    "bethesda": BethesdaEngine,
    "bepinex": BepInExEngine,
    "modfolder": ModFolderEngine,
    "rimworld": RimWorldEngine,
    "red4": RED4Engine,
    "yourgame": YourGameEngine,
}
```

Then use the registry key in the profile:

```json
"engine": "yourgame"
```

### 4. Test

```bash
lsmm --game yourgame check
lsmm --game yourgame install ~/path/to/testmod.zip
lsmm --game yourgame list
lsmm --game yourgame disable testmod
lsmm --game yourgame enable testmod
lsmm --game yourgame uninstall testmod
```

For engines with load order support, also test:

```bash
lsmm --game yourgame order
```

### Opening a PR

- Test end-to-end: install, enable/disable, uninstall, and load order if applicable.
- Add or update tests when the profile/engine touches shared logic (`tests/test_engine_*.py` are good examples).
- Open an issue first if adding a new engine, not just a JSON profile.
- Include the game name, Steam App ID, Nexus domain if known, and a brief description of how mods are installed.
