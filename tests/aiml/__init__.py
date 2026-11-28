"""Make the checkout's benchmark scripts available to plain pytest."""

import sys
from pathlib import Path


root = str(Path(__file__).resolve().parents[2])
if root not in sys.path:
    sys.path.insert(0, root)
