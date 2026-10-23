"""Compatibility launcher for the current service in the parent directory.

This repository previously contained two independent implementations.  Keep
old shortcuts working, but always execute the maintained root-level main.py.
"""

import runpy
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
root_text = str(ROOT)
if root_text in sys.path:
    sys.path.remove(root_text)
sys.path.insert(0, root_text)

runpy.run_path(str(ROOT / "main.py"), run_name="__main__")
