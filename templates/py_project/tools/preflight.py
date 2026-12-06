#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""开跑前一键体检工具 (tools/preflight.py)。"""
from __future__ import annotations

import sys
from pathlib import Path

PROJ_ROOT = Path(__file__).resolve().parents[1]
if str(PROJ_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJ_ROOT))

from main import main as _entry


if __name__ == "__main__":
    sys.argv = [sys.argv[0], "--auto", "--action", "preflight"]
    sys.exit(_entry())
