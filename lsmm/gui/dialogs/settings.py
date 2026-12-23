import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk

from lsmm.core.desktop import open_uri
from lsmm.core.config import (
    get_nexus_api_key, save_nexus_api_key,
    get_steam_root, get_steam_candidates, save_steam_root,
    get_check_updates_on_launch, save_check_updates_on_launch,
    get_download_game_art, save_download_game_art,
    get_game_accent, save_game_accent,
    APPEARANCES, get_appearance, save_appearance,
)
from lsmm.core.version import APP_VERSION_DISPLAY


def build_settings_panel(window) -> Adw.PreferencesPage:
    page = Adw.PreferencesPage()
    page.set_title("Settings")
    page.set_icon_name("preferences-system-symbolic")
    _populate_settings_page(page, window)
    return page


def open_settings_dialog(window) -> None:
    dialog = Adw.PreferencesDialog()
    dialog.set_title("Settings")
    page = Adw.PreferencesPage()
    page.set_title("Settings")
    page.set_icon_name("preferences-system-symbolic")
    _populate_settings_page(page, window, dialog=dialog)
    dialog.add(page)
    dialog.present(window)


def _on_game_accent_toggled(row, _pspec, window) -> None:
    save_game_accent(row.get_active())
    accent = getattr(window, "accent", None)
    if accent is not None:
        accent.set_enabled(row.get_active())


def _on_appearance_selected(row, _pspec) -> None:
    from lsmm.gui.app import apply_appearance
    value = APPEARANCES[row.get_selected()]
    save_appearance(value)
    apply_appearance(value)


def _populate_settings_page(page, window, dialog=None):
    # ── App ───────────────────────────────────────────────────────────────────
    app_group = Adw.PreferencesGroup()
    app_group.set_title("Application")
    page.add(app_group)

    ver_row = Adw.ActionRow()
    ver_row.set_title("Version")
    ver_row.set_subtitle(APP_VERSION_DISPLAY)
    app_group.add(ver_row)

    appearance_row = Adw.ComboRow()
    appearance_row.set_title("Appearance")
    appearance_row.set_subtitle("Dark is the default")
    appearance_row.set_model(Gtk.StringList.new(["Dark", "Light", "Follow System"]))
    appearance_row.set_selected(APPEARANCES.index(get_appearance()))
    appearance_row.connect("notify::selected", _on_appearance_selected)
    app_group.add(appearance_row)

    accent_row = Adw.SwitchRow()
    accent_row.set_title("Game colour as accent")
    accent_row.set_subtitle("Tint buttons and highlights with a colour from the selected game's artwork")
    accent_row.set_active(get_game_accent())
    accent_row.connect("notify::active", _on_game_accent_toggled, window)
    app_group.add(accent_row)

    launch_check_row = Adw.SwitchRow()
    launch_check_row.set_title("Check for updates on launch")
    launch_check_row.set_subtitle("Show notification when a new version is available at startup")
    launch_check_row.set_active(get_check_updates_on_launch())
    launch_check_row.connect(
        "notify::active",
        lambda row, _: save_check_updates_on_launch(row.get_active()),
    )
    app_group.add(launch_check_row)

    art_row = Adw.SwitchRow()
    art_row.set_title("Download missing game art")
    art_row.set_subtitle("Load a game's Steam artwork once from Steam when it is not in your local Steam cache")
    art_row.set_active(get_download_game_art())
    art_row.connect("notify::active", lambda row, _: save_download_game_art(row.get_active()))
    app_group.add(art_row)

    _add_diagnostics_group(page, window)

    # ── Nexus Mods ────────────────────────────────────────────────────────────
    nexus_group = Adw.PreferencesGroup()
    nexus_group.set_title("Nexus Mods")
    page.add(nexus_group)

    nexus_group.set_description(
        "Required for modpack import (collection data) and automatic mod identification (MD5 lookup). "
        "Not required for basic install/uninstall."
    )

    api_row = Adw.PasswordEntryRow()
    api_row.set_title("API Key")
    current_key = get_nexus_api_key() or ""
    api_row.set_text(current_key)
    nexus_group.add(api_row)

    save_btn = Gtk.Button(label="Save")
    save_btn.set_valign(Gtk.Align.CENTER)
    save_btn.add_css_class("suggested-action")

    def _save_key(_btn):
        key = api_row.get_text().strip()
        if key:
            save_nexus_api_key(key)
            window._toast("API key saved")
        else:
            window._toast("API key cannot be empty")

    save_btn.connect("clicked", _save_key)
    api_row.add_suffix(save_btn)

    link_row = Adw.ActionRow()
    link_row.set_title("Get a free API key")
    link_row.set_subtitle("nexusmods.com → Account → API keys")
    link_row.set_activatable(True)
    link_row.add_suffix(Gtk.Image.new_from_icon_name("adw-external-link-symbolic"))

    def _open_nexus(_row, *_):
        open_uri("https://www.nexusmods.com/users/myaccount?tab=api")

    link_row.connect("activated", _open_nexus)
    nexus_group.add(link_row)

    # ── Steam ─────────────────────────────────────────────────────────────────
    steam_group = Adw.PreferencesGroup()
    steam_group.set_title("Steam")
    page.add(steam_group)

    steam_row = Adw.ActionRow()
    steam_row.set_title("Steam root")
    root = get_steam_root()
    steam_row.set_subtitle(str(root) if root else "Not detected")
    steam_group.add(steam_row)

    detect_btn = Gtk.Button(label="Auto-detect")
    detect_btn.set_valign(Gtk.Align.CENTER)

    def _detect(_btn):
        candidates = get_steam_candidates()
        if len(candidates) == 1:
            save_steam_root(candidates[0])
            steam_row.set_subtitle(str(candidates[0]))
            window._toast("Steam root updated")
        elif not candidates:
            window._toast("Steam not found on this system")
        else:
            window._toast(f"{len(candidates)} Steam installs found — set path manually")

    detect_btn.connect("clicked", _detect)
    steam_row.add_suffix(detect_btn)

    # ── App Updates ───────────────────────────────────────────────────────────
    updates_group = Adw.PreferencesGroup()
    updates_group.set_title("App Updates")
    page.add(updates_group)

    update_row = Adw.ActionRow()
    update_row.set_title("Check for updates")
    from lsmm.core import selfupdate
    kind = selfupdate.install_kind()
    if kind == "git":
        subtitle = "Running from a git checkout: fetch new changes and update with one click"
    elif kind == "flatpak" or selfupdate.packaged_info() is not None:
        subtitle = selfupdate.package_update_hint()
    else:
        subtitle = "Check GitHub for a newer version of Linux Steam ModManager"
    update_row.set_subtitle(subtitle)
    updates_group.add(update_row)

    check_btn = Gtk.Button(label="Check Now")
    check_btn.set_valign(Gtk.Align.CENTER)

    def _check(_btn):
        import threading
        from lsmm.core.updater import check_for_update
        from lsmm.gui.dialogs.update_snooze import show_update_snooze_dialog
        from gi.repository import GLib

        if kind == "git":
            from lsmm.gui.dialogs.self_update import check_git_in_background
            if dialog:
                dialog.close()
            check_git_in_background(window, manual=True)
            return

        check_btn.set_sensitive(False)
        check_btn.set_label("Checking…")

        def run():
            result = check_for_update()

            def done():
                check_btn.set_sensitive(True)
                check_btn.set_label("Check Now")
                if result:
                    tag, url = result
                    if dialog:
                        dialog.close()
                    show_update_snooze_dialog(window, tag, url)
                else:
                    window._toast("Linux Steam ModManager is up to date")
            GLib.idle_add(done)

        threading.Thread(target=run, daemon=True).start()

    check_btn.connect("clicked", _check)
    update_row.add_suffix(check_btn)


def _add_diagnostics_group(page, window) -> None:
    """Log level selector and "Export Logs" (issues #72, #75)."""
    from lsmm.core import logsetup

    group = Adw.PreferencesGroup()
    group.set_title("Diagnostics")
    group.set_description(f"Log file: {logsetup.config.LOG_PATH}")
    page.add(group)

    level_row = Adw.ComboRow()
    level_row.set_title("Log level")
    level_row.set_subtitle("How much detail is written to the log file")
    level_row.set_model(Gtk.StringList.new(list(logsetup.LEVELS)))
    level_row.set_selected(logsetup.LEVELS.index(logsetup.get_log_level()))
    level_row.connect(
        "notify::selected",
        lambda row, _: logsetup.save_log_level(logsetup.LEVELS[row.get_selected()]),
    )
    group.add(level_row)

    export_row = Adw.ActionRow()
    export_row.set_title("Export logs")
    export_row.set_subtitle("Zip with logs, system info and installed mods for bug reports (no API key)")
    export_btn = Gtk.Button(label="Export…")
    export_btn.set_valign(Gtk.Align.CENTER)
    export_btn.connect("clicked", lambda _b: export_logs_dialog(window))
    export_row.add_suffix(export_btn)
    group.add(export_row)


def export_logs_dialog(window) -> None:
    """Ask where to save the diagnostics zip, then write it."""
    import datetime

    file_dialog = Gtk.FileDialog()
    file_dialog.set_title("Export Logs")
    file_dialog.set_initial_name(f"lsmm-logs-{datetime.date.today().isoformat()}.zip")
    file_dialog.save(window, None, lambda d, r: _on_export_target(window, d, r))


def _on_export_target(window, file_dialog, result) -> None:
    from lsmm.core.diagnostics import export_logs

    try:
        target = file_dialog.save_finish(result)
    except Exception:
        return  # cancelled
    if target is None or target.get_path() is None:
        return
    activity = getattr(window, "activity_lines", None)
    try:
        path = export_logs(target.get_path(), activity=activity() if callable(activity) else None)
    except Exception as e:
        window._toast(f"Export failed: {e}")
        return
    window._toast(f"Logs exported: {path.name}")
