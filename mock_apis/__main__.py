"""Run one business's simulated API: python -m mock_apis <workspace> [--port N] [--reset]."""

import argparse

import uvicorn

from mock_apis.app import create_app
from mock_apis.store import DATA_DIR, Store

WORKSPACES = sorted(p.name for p in DATA_DIR.iterdir() if (p / "meta.json").exists())

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("workspace", choices=WORKSPACES)
parser.add_argument("--host", default="127.0.0.1")
parser.add_argument("--port", type=int, default=8010)
parser.add_argument("--db", help="File SQLite (mặc định mock_apis/.state/<workspace>.db)")
parser.add_argument(
    "--workspace-id",
    dest="workspace_id_override",
    help="Ghi đè workspace_id trả về trong /meta (vd: moc-mien-v2 dùng chung dữ liệu moc-mien-florist)",
)
parser.add_argument("--reset", action="store_true", help="Nạp lại data.json trước khi chạy")
args = parser.parse_args()

store = Store(args.workspace, args.db)
if args.reset:
    store.reset()
uvicorn.run(
    create_app(args.workspace, store, workspace_id_override=args.workspace_id_override),
    host=args.host,
    port=args.port,
    log_level="warning",
)
