#!/usr/bin/env python3
"""OCCM Web launcher — PyInstaller packaging entry point"""

import sys
import os

# Path fix for PyInstaller-packaged builds
if getattr(sys, "frozen", False):
    _base = sys._MEIPASS  # type: ignore[attr-defined]
    os.chdir(_base)
    sys.path.insert(0, _base)

# Start the occm_web package
from occm_web.__main__ import *  # noqa: F401,F403
