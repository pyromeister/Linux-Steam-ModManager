"""
BaseEngine — abstract interface all engine plugins must implement.
The GUI reads capability flags to decide which panels to show.
"""

from abc import ABC, abstractmethod
from pathlib import Path


class BaseEngine(ABC):
    # --- Capability flags (GUI reads these) ---
    has_load_order: bool = False
    # LOOT only knows Bethesda games: other engines with a load order
    # (RimWorld) must not offer "Sort with LOOT".
    has_loot_sort: bool = False
    has_script_extender: bool = False
    has_activation_toggle: bool = False
    supports_staging: bool = False
    # Kinds from list_mods() that "Enable All" / "Disable All" never touch.
    # Frameworks (BepInEx, RED4ext, SMAPI ...) must stay on: mods need them.
    bulk_toggle_skip_kinds: frozenset = frozenset({"framework"})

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
