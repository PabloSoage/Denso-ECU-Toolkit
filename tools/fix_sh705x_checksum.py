#!/usr/bin/env python3
"""CLI hook: verify / fix SH705x (512KiB / 1MiB) ROM checksum tables.

Usage:
  python tools/fix_sh705x_checksum.py verify path/to/rom.bin
  python tools/fix_sh705x_checksum.py fix path/to/rom.bin -o path/to/out.bin
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from viewer.core.denso_sh705x_checksum import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
