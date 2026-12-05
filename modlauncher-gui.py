#!/usr/bin/env python3
"""Start the GUI straight from a source checkout.

The installed command is 'lsmm-gui' (pip install .). This script works without
installing, as long as the Python dependencies are present.
"""
import sys

try:
    from lsmm.gui.app import main
except ModuleNotFoundError as e:
    if e.name in ("gi",):
        hint = "Install PyGObject, GTK 4 and libadwaita from your distribution (see README, Installation)."
    else:
        hint = 'Install the dependencies with:  pip install -e .   (or: pip install ' + str(e.name) + ")"
    sys.exit(f"LSMM cannot start: Python package '{e.name}' is missing.\n{hint}")

if __name__ == "__main__":
    main()
