#!/usr/bin/env python3
"""Run the CLI straight from a source checkout.

The installed command is 'lsmm' (pip install .). This script works without
installing, as long as the Python dependencies are present.
"""
import sys

try:
    from lsmm.cli import main
except ModuleNotFoundError as e:
    sys.exit(f"LSMM cannot start: Python package '{e.name}' is missing.\n"
             f"Install the dependencies with:  pip install -e .   (or: pip install {e.name})")

if __name__ == "__main__":
    sys.exit(main())
