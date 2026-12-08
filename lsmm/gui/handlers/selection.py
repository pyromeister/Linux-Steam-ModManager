"""Mods tab selection mode: disable or uninstall several mods at once (#159)."""

import logging
import threading

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib

from lsmm.core.activity import ACTIVITY, OK

logger = logging.getLogger(__name__)


def mods_label(n: int) -> str:
    return "1 Mod" if n == 1 else f"{n} Mods"


def confirm_uninstall_selected(win, names: list[str]) -> None:
    if not names or not win.engine:
        return
    count = len(names)
    shown = ", ".join(sorted(names)[:5]) + (f" and {count - 5} more" if count > 5 else "")
    dialog = Adw.MessageDialog(
        transient_for=win,
        heading=f"Uninstall {mods_label(count)}?",
        body=f"This removes all files of: {shown}.",
    )
    dialog.add_response("cancel", "Cancel")
    dialog.add_response("uninstall", f"Uninstall {mods_label(count)}")
    dialog.set_response_appearance("uninstall", Adw.ResponseAppearance.DESTRUCTIVE)
    dialog.set_default_response("cancel")
    dialog.connect("response", lambda d, r: uninstall_selected(win, list(names)) if r == "uninstall" else None)
    dialog.present()


def uninstall_selected(win, names: list[str]) -> None:
    """Uninstall the mods one after the other in a worker, refresh once."""
    engine, slug = win.engine, win._game_slug
    win._end_selection()
    win._progress_start_pulse()

    def run():
        failed = []
        for index, name in enumerate(names, start=1):
            GLib.idle_add(win.status_label.set_text, f"Uninstalling {index}/{len(names)}: {name}…")
            try:
                engine.uninstall(name)
                ACTIVITY.add("Uninstall", name, OK, game=slug)
            except Exception as e:  # noqa: BLE001 - reported below
                logger.exception("Uninstall failed: %s", name)
                failed.append(f"{name} ({e})")
        GLib.idle_add(_finish, win, slug,
                      f"Uninstalled {mods_label(len(names) - len(failed))}"
                      + (f", failed: {'; '.join(failed)}" if failed else ""))

    threading.Thread(target=run, daemon=True).start()


def disable_selected(win, names: list[str]) -> None:
    engine, slug = win.engine, win._game_slug
    if not names or not engine:
        return
    win._end_selection()
    win._progress_start_pulse()

    def run():
        try:
            failed = engine.set_mods_active(names, False) or {}
        except Exception as e:  # noqa: BLE001
            failed = {name: e for name in names}
        done = len(names) - len(failed)
        msg = f"Disabled {mods_label(done)}" + (f", {len(failed)} failed" if failed else "")
        GLib.idle_add(_finish, win, slug, msg)

    threading.Thread(target=run, daemon=True).start()


def _finish(win, slug: str, message: str) -> bool:
    win._progress_done()
    win.status_label.set_text("Ready")
    if win._game_slug == slug:
        win._refresh_all()
        win._update_setup_btn()
    win._toast(message)
    return GLib.SOURCE_REMOVE
