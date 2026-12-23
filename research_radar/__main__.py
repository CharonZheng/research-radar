"""Allow running via `python3 -m research_radar`."""

from __future__ import annotations

import sys

from research_radar.cli import main

if __name__ == "__main__":
    sys.exit(main())
