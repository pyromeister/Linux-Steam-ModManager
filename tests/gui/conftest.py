"""Shared GUI test fixtures."""
import pytest


@pytest.fixture(scope="session")
def app():
    """One registered ModManagerApp for every GUI test.

    A second app registered on the same D-Bus path fails, so test modules
    share this one instead of building their own.
    """
    try:
        import gi
        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        from gi.repository import Gio
    except (ImportError, ValueError) as exc:
        pytest.skip(f"GTK4/libadwaita not available: {exc}")
    from lsmm.gui.app import ModManagerApp
    application = ModManagerApp()
    application.set_flags(application.get_flags() | Gio.ApplicationFlags.NON_UNIQUE)
    application.register(None)
    return application
