#!/usr/bin/env python3
"""Legacy entry point — use the 'lsmm' command instead (pip install -e .)."""
import sys

from lsmm.cli import main

if __name__ == "__main__":
    sys.exit(main())
