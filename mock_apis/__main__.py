"""Run one business's simulated API: python -m mock_apis <workspace> [--port N] [--reset] [--without g1,g2]."""

import argparse
from datetime import datetime

import uvicorn

from business_api.contract import Capability
from mock_apis.app import create_app, drop_capabilities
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
parser.add_argument(
    "--frozen-clock",
    action="store_true",
    help="Giữ nguyên giờ giả lập cố định trong data.json thay vì đồng bộ theo giờ hiện tại",
)
parser.add_argument(
    "--without",
    default="",
    help=f"Giả lập tiệm KHÔNG cài các nhóm này (bỏ khỏi /meta), cách nhau dấu phẩy: {', '.join(Capability)}",
)
args = parser.parse_args()
groups = [g.strip() for g in args.without.split(",") if g.strip()]
unknown = sorted(set(groups) - set(Capability))
if unknown:
    parser.error(f"--without không có nhóm {unknown}; chỉ nhận {', '.join(Capability)}")

store = Store(args.workspace, args.db)
if args.reset:
    store.reset()
if not args.frozen_clock:
    store.load({"now": datetime.now(store.now.tzinfo).replace(microsecond=0).isoformat()})
if groups:
    store.meta = drop_capabilities(store.meta, groups)
uvicorn.run(
    create_app(args.workspace, store, workspace_id_override=args.workspace_id_override),
    host=args.host,
    port=args.port,
    log_level="warning",
)
