"""Run the pipeline CLI directly: ``python -m kost_compass.pipeline``."""

from __future__ import annotations

import sys

from ..cli import main

if __name__ == '__main__':
    raise SystemExit(main(['pipeline', *sys.argv[1:]]))
