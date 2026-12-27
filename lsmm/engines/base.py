"""
BaseEngine — abstract interface all engine plugins must implement.
The GUI reads capability flags to decide which panels to show.
"""

import logging
from abc import ABC, abstractmethod
from pathlib import Path

logger = logging.getLogger(__name__)


class BaseEngine(ABC):
    # --- Capability flags (GUI reads these) ---
    has_load_order: bool = False
    # LOOT only knows Bethesda games: other engines with a load order
    # (RimWorld) must not offer "Sort with LOOT".
    has_loot_sort: bool = False
    # Plugin files in a load order that a Nexus collection can prescribe (#104).
    has_plugin_order: bool = False
    has_script_extender: bool = False
    has_activation_toggle: bool = False
    supports_staging: bool = False
    # Kinds from list_mods() that "Enable All" / "Disable All" never touch.
    # Frameworks (BepInEx, RED4ext, SMAPI ...) must stay on: mods need them.
    bulk_toggle_skip_kinds: frozenset = frozenset({"framework"})
    # DLLs the framework proxies under Proton (BepInEx: winhttp, RED4ext:
    # version + winmm). LSMM writes ``WINEDLLOVERRIDES="<dll>=n,b"`` into the
    # game's Steam launch options for them (#34).
    wine_dll_overrides: tuple[str, ...] = ()

    def __init__(self, game_profile: dict):
        self.profile = game_profile

    @property
    def game_slug(self) -> str | None:
        """The game's slug: the key of this game's mods in the manifest (#79)."""
        return (self.profile or {}).get("slug")

    def framework_check_path(self) -> Path | None:
        """File or folder the Mod Engine page checks to show the framework is present.

        Defaults to the profile's ``executable`` or the framework's name, relative
        to the game root. Engines override this when the name on disk differs.
        """
        root = getattr(self, "game_root", None)
        name = self.framework_config.get("executable") or getattr(self, "framework_name", None)
        return Path(root) / name if root and name else None

    @property
    def framework_config(self) -> dict:
        """Return the framework-specific profile config dict (e.g. bepinex/smapi block)."""
        return {}

    # --- Steam launch options (#34) ---

    def needs_wine_dll_overrides(self) -> bool:
        """True for a Proton game whose framework loads through a proxy DLL."""
        return bool(self.wine_dll_overrides) and bool((self.profile or {}).get("proton"))

    def apply_wine_dll_overrides(self):
        """Merge this engine's DLL overrides into every Steam user's launch options.

        Idempotent; other launch options are kept. Returns the
        :class:`~lsmm.core.steam_launch.LaunchUpdate`. Raises RuntimeError when
        Steam or a launch-options block for the game cannot be found, so the
        caller can fall back to showing the option for manual copying.
        """
        from lsmm.core import config, steam_launch
        steam_root = config.get_steam_root()
        if steam_root is None:
            raise RuntimeError(
                f"Steam root was not found; cannot configure {self._override_label()} DLL overrides"
            )
        update = steam_launch.update_wine_dll_overrides(
            steam_root, self.profile["steam_app_id"], add=self.wine_dll_overrides,
        )
        if not update.found:
            raise RuntimeError(
                "No Steam localconfig.vdf has launch options for this game yet; "
                "start the game from Steam once (or open its Properties) and retry"
            )
        if update.failed and not update.changed and not any(
            self._has_overrides(option) for option in update.options
        ):
            raise RuntimeError("Could not write Steam launch options (localconfig.vdf)")
        return update

    def configure_launch(self):
        """Prepare the launch: write DLL overrides where needed, else build the option.

        Returns a :class:`~lsmm.core.steam_launch.LaunchSetup`. Engines whose
        framework needs DLL overrides under Proton get them written into Steam;
        if that is impossible, the option comes back for manual copying with
        the reason. Other engines return :meth:`setup_launch` unchanged.
        Raises RuntimeError when the framework is not installed.
        """
        from lsmm.core import config, steam_launch
        if not self.needs_wine_dll_overrides():
            return steam_launch.LaunchSetup(self.setup_launch(), automatic=False)
        installed = getattr(self, "is_framework_installed", lambda: True)
        if not installed():
            raise RuntimeError(f"{self._override_label()} is not installed — install it first")
        try:
            update = self.apply_wine_dll_overrides()
        except RuntimeError as error:
            manual = steam_launch.merge_wine_dll_overrides("", self.wine_dll_overrides)
            return steam_launch.LaunchSetup(manual, automatic=False, problem=str(error))
        return steam_launch.LaunchSetup(
            update.options[0],
            automatic=True,
            steam_running=steam_launch.steam_is_running(config.get_steam_root()),
        )

    def setup_launch(self) -> str:
        """The Steam launch option this game's framework needs."""
        raise NotImplementedError

    def ensure_wine_dll_overrides(self) -> str | None:
        """Set the overrides after a framework install, if this game needs them.

        Best effort, so an install never fails on it: returns the resulting
        launch options, or None when nothing was needed or could be written (no
        Steam found, game never started from Steam ...). The launch setup
        dialog then shows the option for manual copying.
        """
        installed = getattr(self, "is_framework_installed", lambda: True)
        if not self.needs_wine_dll_overrides() or not installed():
            return None
        try:
            return self.apply_wine_dll_overrides().options[0]
        except Exception as error:  # noqa: BLE001 - reported, never fatal
            logger.warning(
                "%s DLL override not set automatically: %s", self._override_label(), error
            )
            return None

    def remove_wine_dll_overrides(self) -> bool:
        """Take this engine's DLL overrides out of the Steam launch options again.

        Best effort, for when the framework is uninstalled: returns True when a
        file changed, never raises.
        """
        if not self.needs_wine_dll_overrides():
            return False
        from lsmm.core import config, steam_launch
        try:
            steam_root = config.get_steam_root()
            if steam_root is None:
                return False
            update = steam_launch.update_wine_dll_overrides(
                steam_root, self.profile["steam_app_id"], remove=self.wine_dll_overrides,
            )
        except Exception:  # noqa: BLE001 - uninstall must not fail on this
            logger.warning(
                "Could not remove DLL overrides from Steam launch options", exc_info=True
            )
            return False
        return bool(update.changed)

    def _has_overrides(self, option: str) -> bool:
        from lsmm.core import steam_launch
        return steam_launch.merge_wine_dll_overrides(option, self.wine_dll_overrides) == option.strip()

    def _override_label(self) -> str:
        return getattr(self, "framework_name", None) or "framework"

    # --- Libraries mods depend on (Engine tab) ---

    def dependency_status(self) -> list[dict]:
        """Libraries this game's mods often need, shown read-only in the Engine tab.

        Each entry: ``name``, ``installed`` (bool), ``version`` (str or None),
        ``url`` (where the user gets it) and ``latest`` (callable returning
        the newest version or None; may use the network, so call it in a
        thread; implementations ask at most once per run). Empty by default.
        """
        return []

    # --- Required ---

    @abstractmethod
    def install(
        self,
        archive_path: Path,
        mod_name: str | None = None,
        force: bool = False,
        nexus_meta: dict | None = None,
        fomod_files: list[tuple[str, str]] | None = None,
    ) -> None:
        """Extract archive and install mod files to the correct locations.
        Raises ConflictError if files would overwrite tracked mods (unless force=True).
        nexus_meta: optional Nexus file metadata dict ({game_domain, mod_id, file_id}).

        Engines with supports_staging = True must also accept a ``staging``
        keyword argument: the GUI passes staging=True to them.
        """

    @abstractmethod
    def uninstall(self, mod_name: str) -> None:
        """Remove all files belonging to mod_name."""

    @abstractmethod
    def list_mods(self) -> list[dict]:
        """Return list of installed mods: [{name, active, files}]"""

    # --- Hints for the mod list ---

    def mod_conflicts(self) -> dict[str, dict[str, list[str]]]:
        """Installed mods that claim the same files: ``{mod: {other: [file, ...]}}``.

        The default reads the manifest: two entries listing the same target
        file means the later install overwrote the earlier one. Engines that
        know more (rule-based conflicts, plugin records) may override this.
        It must stay cheap: the GUI calls it on every mod list refresh.
        """
        from lsmm.core.installer import load_manifest
        from lsmm.core.conflicts import file_conflicts
        return file_conflicts(load_manifest(self.game_slug), self.game_slug)

    # --- Load order (only implement if has_load_order = True) ---

    def get_load_order(self) -> list[str]:
        raise NotImplementedError

    def set_load_order(self, order: list[str]) -> None:
        raise NotImplementedError

    # --- Plugin order (only implement if has_plugin_order = True) ---

    def get_plugin_order(self) -> tuple[list[str], set[str]]:
        """Every listed plugin in order (also inactive ones), and the lower-case
        names of plugin files that are present but not listed (base game)."""
        raise NotImplementedError

    def move_mod(self, mod_name: str, new_position: int) -> None:
        order = self.get_load_order()
        if mod_name not in order:
            raise ValueError(f"Mod not in load order: {mod_name}")
        order.remove(mod_name)
        order.insert(new_position, mod_name)
        self.set_load_order(order)

    # --- Activation (only implement if has_activation_toggle = True) ---

    def enable_mod(self, mod_name: str) -> None:
        raise NotImplementedError

    def disable_mod(self, mod_name: str) -> None:
        raise NotImplementedError

    def set_mods_active(
        self, mod_names: list[str], active: bool, on_progress=None,
    ) -> dict[str, Exception]:
        """Enable or disable several mods; one failure does not stop the rest.

        Returns the mods that failed, mapped to their error. Engines override
        this when a batch can be done more cheaply than mod by mod.
        ``on_progress(done, total)`` is called after each mod.
        """
        failures: dict[str, Exception] = {}
        toggle = self.enable_mod if active else self.disable_mod
        for index, name in enumerate(mod_names, 1):
            try:
                toggle(name)
            except Exception as error:  # noqa: BLE001 - reported per mod
                failures[name] = error
            if on_progress:
                on_progress(index, len(mod_names))
        return failures

    def apply_mod_states(self, states: dict[str, bool], on_progress=None) -> dict[str, Exception]:
        """Enable and disable many mods at once, e.g. to load a profile.

        ``states`` maps a mod name to the state it should have. Disables run
        first, so files they free are available to the mods enabled after
        them. Returns the mods that failed, mapped to their error;
        ``on_progress(done, total)`` counts over both steps.
        """
        disable = [name for name, active in states.items() if not active]
        enable = [name for name, active in states.items() if active]
        total = len(disable) + len(enable)
        failures: dict[str, Exception] = {}
        if disable:
            failures.update(self.set_mods_active(
                disable, False,
                on_progress=(lambda done, _t: on_progress(done, total)) if on_progress else None,
            ))
        if enable:
            offset = len(disable)
            failures.update(self.set_mods_active(
                enable, True,
                on_progress=(lambda done, _t: on_progress(offset + done, total)) if on_progress else None,
            ))
        return failures
