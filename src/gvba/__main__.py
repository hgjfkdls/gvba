"""Permite ejecutar ``python -m gvba``."""

from __future__ import annotations

import sys

from gvba.cli.main import main

if __name__ == "__main__":
    sys.exit(main())
