"""Root pytest bootstrap: make evals/ import backend/src packages (agents, tools, utils...)."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
_SRC = ROOT / "backend" / "src"
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))
