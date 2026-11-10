"""Act as staff on the ticket DB the backend uses (stand-in for the staff inbox, BizCare §5.3).

    python scripts/staff_ticket.py list moc-mien-florist
    python scripts/staff_ticket.py set moc-mien-florist TK123456 in_progress [--note "đã gọi khách"]

`set` goes through TicketService.staff_update, so invalid changes are blocked and logged, and a real
change queues a notification for the customer's chat (the widget shows it within a few seconds).
Uses TICKETS_DB_PATH if set, otherwise data/tickets.db at the repo root (same as the backend).
Run from backend/.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(BACKEND_DIR / "src"), str(BACKEND_DIR.parent)]
if sys.stdout.encoding and sys.stdout.encoding.lower() not in ("utf-8", "utf8"):
    sys.stdout.reconfigure(encoding="utf-8")

from schemas.ticket import TicketStatus  # noqa: E402
from utils.text import mask_phone  # noqa: E402

from tools.ticket_service import InvalidTransition, default_ticket_service  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    ls = sub.add_parser("list", help="newest tickets of a workspace")
    ls.add_argument("workspace")
    st = sub.add_parser("set", help="change a ticket's status as staff")
    st.add_argument("workspace")
    st.add_argument("ticket_id")
    st.add_argument("status", choices=[s.value for s in TicketStatus])
    st.add_argument("--note")
    args = parser.parse_args()

    service = default_ticket_service()
    if args.cmd == "list":
        for t in service.store.list_for_workspace(args.workspace, limit=20):
            print(
                f"{t.ticket_id}  {t.status:<16} {t.category:<15} {t.priority:<7} "
                f"{mask_phone(t.customer_ref)}  conv={t.conversation_id}  {t.summary[:60]}"
            )
        return 0

    before = service.store.get(args.workspace, args.ticket_id)
    try:
        ticket = service.staff_update(
            args.workspace,
            args.ticket_id,
            status=TicketStatus(args.status),
            note=args.note,
        )
    except KeyError:
        print(f"Không có ticket {args.ticket_id} trong {args.workspace}.")
        return 1
    except InvalidTransition as err:
        print(f"Bị chặn (đã ghi log): {err}")
        return 1
    print(f"{ticket.ticket_id} -> {ticket.status}")
    if before is None or before.status == ticket.status:
        print("Trạng thái không đổi: không gửi thông báo cho khách.")
        return 0
    notes = service.store.notifications(args.workspace, ticket_id=ticket.ticket_id)
    if notes:
        n = notes[-1]
        print(
            f"Thông báo cho khách: {n.status}{f' ({n.reason})' if n.reason else ''} via {n.channel}"
        )
        print(f"  {n.text}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
