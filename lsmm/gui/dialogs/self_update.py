"""Dialogs for updating LSMM itself (see lsmm.core.selfupdate)."""
import logging
import threading

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib

from lsmm.core import selfupdate
from lsmm.core.config import is_update_snoozed, set_update_snooze

log = logging.getLogger(__name__)


def check_git_in_background(window, manual: bool = False) -> None:
    """Fetch and compare the checkout; show a dialog when there is something to do.

    On launch (manual=False) failures and "up to date" stay silent and snoozed
    updates are skipped. From the Settings button (manual=True) every outcome
    is reported.
    """
    root = selfupdate.repo_root()

    def run():
        try:
            status = selfupdate.check_git(root)
        except selfupdate.GitError as e:
            log.info("Self-update check failed: %s", e)
            if manual:
                GLib.idle_add(window._toast, f"Update check failed: {e}")
            return
        if not status.update_available:
            if manual:
                msg = status.problem or "Linux Steam ModManager is up to date"
                GLib.idle_add(window._toast, msg)
            return
        if not manual and is_update_snoozed(status.remote_head):
            return
        GLib.idle_add(show_git_update_dialog, window, root, status)

    threading.Thread(target=run, daemon=True).start()


def show_git_update_dialog(window, root, status) -> bool:
    lines = [f"{status.behind} new change(s) on {status.upstream}:"]
    lines += [f"• {c}" for c in status.commits]
    if status.behind > len(status.commits):
        lines.append(f"• … and {status.behind - len(status.commits)} more")
    if status.problem:
        lines += ["", status.problem]
    dialog = Adw.MessageDialog(
        transient_for=window,
        heading="Update available",
        body="\n".join(lines),
    )
    dialog.add_response("day", "Remind Tomorrow")
    dialog.add_response("never", "Skip These Changes")
    if status.can_update:
        dialog.add_response("update", "Update & Restart")
        dialog.set_response_appearance("update", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("update")
    dialog.set_close_response("day")

    def on_response(_d, response):
        if response == "update":
            _run_update(window, root)
        elif response == "day":
            set_update_snooze(1, status.remote_head)
        elif response == "never":
            set_update_snooze(None, status.remote_head)

    dialog.connect("response", on_response)
    dialog.present()
    return False


def _run_update(window, root) -> None:
    window._toast("Updating Linux Steam ModManager…")

    def run():
        try:
            result = selfupdate.apply_git_update(root)
        except selfupdate.GitError as e:
            GLib.idle_add(_show_message, window, "Update failed", str(e))
            return
        GLib.idle_add(_show_restart_dialog, window, result)

    threading.Thread(target=run, daemon=True).start()


def _show_message(window, heading: str, body: str) -> bool:
    dialog = Adw.MessageDialog(transient_for=window, heading=heading, body=body)
    dialog.add_response("ok", "OK")
    dialog.present()
    return False


def _show_restart_dialog(window, result) -> bool:
    if not result.updated:
        window._toast("Linux Steam ModManager is up to date")
        return False
    body = f"Updated to {result.new_head[:8]} ({len(result.changed_files)} files changed)."
    if result.deps_message:
        body += "\n\n" + result.deps_message
    can_restart = result.deps in ("unchanged", "installed")
    if can_restart:
        body += "\n\nRestart now to use the new version."
    else:
        body += "\n\nStart LSMM again after installing them."
    dialog = Adw.MessageDialog(transient_for=window, heading="Update installed", body=body)
    dialog.add_response("later", "Later")
    if can_restart:
        dialog.add_response("restart", "Restart Now")
        dialog.set_response_appearance("restart", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("restart")
    dialog.connect("response", lambda _d, r: selfupdate.restart() if r == "restart" else None)
    dialog.present()
    return False
