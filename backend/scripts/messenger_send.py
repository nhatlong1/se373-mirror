"""Try the Messenger sender by hand (P3-T12): who wrote lately, send a test text, prove the 24-hour block.

    python scripts/messenger_send.py list moc-mien-florist
        Messenger customers of the workspace and when each last wrote (window open / closed).
    python scripts/messenger_send.py send moc-mien-florist <PSID> "Tin thử từ BizCare"
        Sends through services.messenger.send_text, exactly like the agent's replies (window check, Send API).
    python scripts/messenger_send.py send moc-mien-florist <PSID> "Tin thử" --backdate-hours 25
        First moves the customer's last message 25 hours back in the ticket DB, so the send is BLOCKED with
        reason OUTSIDE_24H_WINDOW: Meta is not called, the attempt is logged (log line + portal S9 list).
        The customer's next message opens the window again.

Uses the same .env, data/tickets.db and data/channels.db as the backend. Run from backend/ (the key that
opens the page token lives in backend/data/checkpoints/). Never prints the token.
"""

from __future__ import annotations

import argparse
import logging
import sqlite3
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(BACKEND_DIR / "src"), str(BACKEND_DIR.parent)]
if sys.stdout.encoding and sys.stdout.encoding.lower() not in ("utf-8", "utf8"):
    sys.stdout.reconfigure(encoding="utf-8")

from schemas.ticket import MESSENGER_SESSION_PREFIX, Channel  # noqa: E402
from services.messenger import SendKind, conversation_id_for, send_text  # noqa: E402
from tools.ticket_notify import messenger_window_open  # noqa: E402
from tools.ticket_service import default_ticket_service  # noqa: E402


def _list(workspace: str) -> int:
    store = default_ticket_service().store
    store.last_inbound(
        workspace, ""
    )  # opens the DB (creates the tables on a fresh install)
    with sqlite3.connect(store.path) as db:
        rows = db.execute(
            "SELECT conversation_id, at FROM last_inbound WHERE workspace_id = ? AND conversation_id LIKE ? "
            "ORDER BY at DESC",
            (workspace, MESSENGER_SESSION_PREFIX + "%"),
        ).fetchall()
    if not rows:
        print(f"Chưa có khách Messenger nào nhắn vào {workspace}.")
        return 0
    now = datetime.now(UTC)
    for conversation_id, at in rows:
        last = datetime.fromisoformat(at)
        state = "mở" if messenger_window_open(last, now) else "ĐÓNG"
        print(
            f"PSID {conversation_id[len(MESSENGER_SESSION_PREFIX):]}  tin cuối {at}  cửa sổ 24h: {state}"
        )
    return 0


def _send(workspace: str, psid: str, text: str, backdate_hours: float | None) -> int:
    if backdate_hours is not None:
        at = datetime.now(UTC) - timedelta(hours=backdate_hours)
        default_ticket_service().store.record_inbound(
            workspace, conversation_id_for(psid), Channel.MESSENGER, at
        )
        print(
            f"Đã lùi tin cuối của khách về {at.isoformat(timespec='seconds')} ({backdate_hours} giờ trước)."
        )
    outcome = send_text(workspace, psid, text, kind=SendKind.MANUAL)
    print(
        f"Kết quả: {outcome.status}"
        + (f" ({outcome.reason})" if outcome.reason else "")
    )
    if outcome.detail:
        print(f"Chi tiết: {outcome.detail}")
    if outcome.message_ids:
        print(f"message_id: {', '.join(outcome.message_ids)}")
    return 0 if outcome.sent else 1


def main() -> int:
    logging.basicConfig(
        level=logging.INFO, format="%(levelname)s %(name)s: %(message)s"
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    ls = sub.add_parser("list", help="Messenger customers of a workspace")
    ls.add_argument("workspace")
    sd = sub.add_parser("send", help="send one text through the Messenger sender")
    sd.add_argument("workspace")
    sd.add_argument("psid")
    sd.add_argument("text")
    sd.add_argument("--backdate-hours", type=float, default=None)
    args = parser.parse_args()
    if args.cmd == "list":
        return _list(args.workspace)
    return _send(args.workspace, args.psid, args.text, args.backdate_hours)


if __name__ == "__main__":
    raise SystemExit(main())
