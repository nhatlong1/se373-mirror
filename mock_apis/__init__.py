"""Simulated business APIs of the sample businesses, implementing exactly the standard in docs/business-api/.

One program; each business runs as its own process with its own data (data/<workspace>/):

    python -m mock_apis moc-mien-florist --port 8010
    python -m mock_apis iron-viet-fitness --port 8001

The source data is JSON; on first run it is loaded into a SQLite file (mock_apis/.state/), after which every read /
write goes to SQLite. The /_admin/* endpoints are used to reset, load scenarios, inspect data, approve requests and
inject faults (see mock_apis/README.md).
"""

import sys
from pathlib import Path

# Mock dùng chung model của chuẩn API (backend/src/business_api) để chắc chắn trả đúng định dạng.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend" / "src"))
