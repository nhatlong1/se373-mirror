"""Tests for promoted ticket columns, legacy migration, composite indexes, FTS5 search, and zero-JSON list/dashboard."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from api.v1.endpoints.staff_tickets import get_service
from main import app
from schemas.ticket import Actor, Category, Channel, HistoryEntry, Priority, Ticket, TicketStatus
from tools.ticket_service import TicketService
from tools.ticket_store import TicketStore

LEGACY_SCHEMA = """
CREATE TABLE tickets (
    ticket_id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    customer_ref TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    body TEXT NOT NULL
);
CREATE INDEX idx_tickets_customer ON tickets (workspace_id, customer_ref, created_at);
"""


def _make_ticket(
    ticket_id: str,
    workspace_id: str = "ws-alpha",
    *,
    customer_ref: str = "0912345678",
    status: TicketStatus = TicketStatus.OPEN,
    priority: Priority = Priority.NORMAL,
    priority_reason: str = "Standard issue",
    category: Category = Category.ORDER_PROBLEM,
    channel: Channel = Channel.WIDGET,
    summary: str = "Order delayed",
    details: str = "Full ticket details for detail view.",
    related_order_or_booking: str | None = "ORD-1001",
    created_at: datetime | None = None,
    updated_at: datetime | None = None,
) -> Ticket:
    now = created_at or datetime.now(UTC)
    upd = updated_at or now
    return Ticket(
        ticket_id=ticket_id,
        workspace_id=workspace_id,
        customer_ref=customer_ref,
        status=status,
        priority=priority,
        priority_reason=priority_reason,
        category=category,
        channel=channel,
        summary=summary,
        details=details,
        related_order_or_booking=related_order_or_booking,
        created_at=now,
        updated_at=upd,
        history=[HistoryEntry(at=now, actor=Actor.AGENT, action="created")],
    )


# ------------------------------------------------------------------ 1. Legacy migration
def test_legacy_db_migration_backfills_columns_indexes_and_fts_idempotently(tmp_path: Path):
    db_path = tmp_path / "legacy_tickets.db"
    t1 = _make_ticket(
        "TK-LEG-001",
        "ws-alpha",
        customer_ref="0912345678",
        status=TicketStatus.OPEN,
        priority=Priority.URGENT,
        priority_reason="Allergy reported",
        category=Category.HEALTH_SAFETY,
        channel=Channel.MESSENGER,
        summary="Khách bị dị ứng phấn hoa",
        related_order_or_booking="ORD-9001",
    )
    t2 = _make_ticket(
        "TK-LEG-002",
        "ws-alpha",
        customer_ref="0987654321",
        status=TicketStatus.RESOLVED,
        priority=Priority.LOW,
        priority_reason="Minor feedback",
        category=Category.OTHER,
        channel=Channel.WIDGET,
        summary="Hỏi thêm thông tin giao hàng",
        related_order_or_booking=None,
    )

    # Seed legacy 6-column database directly via sqlite3
    raw = sqlite3.connect(db_path)
    raw.executescript(LEGACY_SCHEMA)
    for t in (t1, t2):
        raw.execute(
            "INSERT INTO tickets VALUES (?, ?, ?, ?, ?, ?)",
            (
                t.ticket_id,
                t.workspace_id,
                t.customer_ref,
                str(t.status),
                t.created_at.isoformat(),
                t.model_dump_json(),
            ),
        )
    raw.commit()
    raw.close()

    # Open with TicketStore: triggers migration, backfill, index creation, and FTS5 rebuild
    store = TicketStore(db_path)
    try:
        summaries = store.list_summaries("ws-alpha")
        assert len(summaries) == 2
        by_id = {row.ticket_id: row for row in summaries}

        assert by_id["TK-LEG-001"].priority == "urgent"
        assert by_id["TK-LEG-001"].priority_reason == "Allergy reported"
        assert by_id["TK-LEG-001"].category == "health_safety"
        assert by_id["TK-LEG-001"].channel == "messenger"
        assert by_id["TK-LEG-001"].summary == "Khách bị dị ứng phấn hoa"
        assert by_id["TK-LEG-001"].related_order_or_booking == "ORD-9001"
        assert by_id["TK-LEG-001"].updated_at == t1.updated_at.isoformat()

        assert by_id["TK-LEG-002"].priority == "low"
        assert by_id["TK-LEG-002"].related_order_or_booking is None

        # FTS5 populated during migration
        fts_hits = store.list_summaries("ws-alpha", search="dị ứng")
        assert [r.ticket_id for r in fts_hits] == ["TK-LEG-001"]

        # Verify indexes exist
        conn = store._conn()
        indexes = {row[1] for row in conn.execute("PRAGMA index_list(tickets)").fetchall()}
        assert "idx_tickets_workspace_created" in indexes
        assert "idx_tickets_workspace_status_priority_created" in indexes
    finally:
        store.close()

    # Reopening is idempotent and preserves all data & FTS5 integrity
    reopened = TicketStore(db_path)
    try:
        assert len(reopened.list_summaries("ws-alpha")) == 2
        assert reopened.count_by_status("ws-alpha") == {"open": 1, "resolved": 1}
        reopened._conn().execute("INSERT INTO tickets_fts(tickets_fts) VALUES ('integrity-check')")
    finally:
        reopened.close()


# ------------------------------------------------------------------ 2. EXPLAIN QUERY PLAN
def test_explain_query_plan_uses_composite_indexes_without_temp_btree():
    store = TicketStore(":memory:")
    base = datetime(2026, 1, 1, tzinfo=UTC)
    statuses = list(TicketStatus)
    priorities = list(Priority)
    for i in range(200):
        store.save(
            _make_ticket(
                f"TK-QP-{i:04d}",
                "ws-alpha" if i < 150 else "ws-beta",
                status=statuses[i % len(statuses)],
                priority=priorities[i % len(priorities)],
                created_at=base + timedelta(seconds=i),
            )
        )

    conn = store._conn()
    conn.execute("ANALYZE")

    plans = {
        "unfiltered": conn.execute(
            "EXPLAIN QUERY PLAN SELECT ticket_id FROM tickets "
            "WHERE workspace_id = ? ORDER BY created_at DESC LIMIT 50 OFFSET 0",
            ("ws-alpha",),
        ).fetchall(),
        "status_only": conn.execute(
            "EXPLAIN QUERY PLAN SELECT ticket_id FROM tickets "
            "WHERE workspace_id = ? AND status = ? ORDER BY created_at DESC LIMIT 50 OFFSET 0",
            ("ws-alpha", "open"),
        ).fetchall(),
        "priority_only": conn.execute(
            "EXPLAIN QUERY PLAN SELECT ticket_id FROM tickets "
            "WHERE workspace_id = ? AND priority = ? ORDER BY created_at DESC LIMIT 50 OFFSET 0",
            ("ws-alpha", "high"),
        ).fetchall(),
        "status_and_priority": conn.execute(
            "EXPLAIN QUERY PLAN SELECT ticket_id FROM tickets "
            "WHERE workspace_id = ? AND status = ? AND priority = ? ORDER BY created_at DESC LIMIT 50 OFFSET 0",
            ("ws-alpha", "open", "high"),
        ).fetchall(),
        "count_by_status": conn.execute(
            "EXPLAIN QUERY PLAN SELECT status, COUNT(*) FROM tickets WHERE workspace_id = ? GROUP BY status",
            ("ws-alpha",),
        ).fetchall(),
        "count_by_status_and_priority": conn.execute(
            "EXPLAIN QUERY PLAN SELECT status, priority, COUNT(*) FROM tickets "
            "WHERE workspace_id = ? GROUP BY status, priority",
            ("ws-alpha",),
        ).fetchall(),
    }

    for label, rows in plans.items():
        plan_text = " | ".join(str(r[3]) for r in rows)
        assert "USE TEMP B-TREE FOR ORDER BY" not in plan_text, f"{label}: {plan_text}"
        assert "USE TEMP B-TREE FOR GROUP BY" not in plan_text, f"{label}: {plan_text}"
        assert "USING INDEX" in plan_text or "USING COVERING INDEX" in plan_text, f"{label}: {plan_text}"


# ------------------------------------------------------------------ 3. FTS5 search & trigger sync
def test_fts5_search_matches_fields_special_punctuation_and_enforces_workspace_isolation():
    store = TicketStore(":memory:")
    t1 = _make_ticket(
        "TK-SRCH-001",
        "ws-alpha",
        customer_ref="0912345678",
        summary='Khách dị ứng (10:30) "gấp" OR NOT foo:bar',
        related_order_or_booking="MM10001",
    )
    t2 = _make_ticket(
        "TK-SRCH-002",
        "ws-alpha",
        customer_ref="0987654321",
        summary="Giao sai màu hoa hồng",
        related_order_or_booking="MM20002",
    )
    t3_other_ws = _make_ticket(
        "TK-SRCH-003",
        "ws-beta",
        customer_ref="0912345678",
        summary="Khách dị ứng ở workspace khác",
        related_order_or_booking="MM10001",
    )
    for t in (t1, t2, t3_other_ws):
        store.save(t)

    # Match by ticket_id, summary, related_order_or_booking, customer_ref
    assert [r.ticket_id for r in store.list_summaries("ws-alpha", search="TK-SRCH-001")] == ["TK-SRCH-001"]
    assert [r.ticket_id for r in store.list_summaries("ws-alpha", search="dị ứng")] == ["TK-SRCH-001"]
    assert [r.ticket_id for r in store.list_summaries("ws-alpha", search="MM20002")] == ["TK-SRCH-002"]
    assert [r.ticket_id for r in store.list_summaries("ws-alpha", search="0987654321")] == ["TK-SRCH-002"]
    assert [r.ticket_id for r in store.list_summaries("ws-alpha", search="0912")] == ["TK-SRCH-001"]

    # Workspace isolation enforced on FTS5 join
    assert [r.ticket_id for r in store.list_summaries("ws-beta", search="dị ứng")] == ["TK-SRCH-003"]
    assert store.count_by_status("ws-alpha", search="dị ứng") == {"open": 1}

    # Special punctuation & FTS5 operators never raise syntax errors
    adversarial_inputs = [
        '"gấp"',
        "foo:bar",
        "nonexistent_column:baz",
        "10:30",
        "OR NOT",
        "AND",
        "NEAR/3",
        "(10:30)",
        "foo(",
        "*",
        "---",
        "!!!",
        '""',
        "^foo",
        "-foo",
        "a+b",
        "dị\x00ứng",
    ]
    for query in adversarial_inputs:
        rows = store.list_summaries("ws-alpha", search=query)
        assert isinstance(rows, list)
        counts = store.count_by_status("ws-alpha", search=query)
        assert isinstance(counts, dict)


def test_fts5_triggers_stay_in_sync_on_update_and_delete():
    store = TicketStore(":memory:")
    t = _make_ticket(
        "TK-SYNC-001",
        "ws-alpha",
        summary="Original broken vase",
        related_order_or_booking="ORD-OLD",
    )
    store.save(t)
    assert [r.ticket_id for r in store.list_summaries("ws-alpha", search="broken")] == ["TK-SYNC-001"]

    # Update via save()
    updated = t.model_copy(
        update={
            "summary": "Replaced with fresh bouquet",
            "related_order_or_booking": "ORD-NEW",
            "status": TicketStatus.IN_PROGRESS,
        }
    )
    store.save(updated)
    assert store.list_summaries("ws-alpha", search="broken") == []
    assert [r.ticket_id for r in store.list_summaries("ws-alpha", search="bouquet")] == ["TK-SYNC-001"]
    assert [r.ticket_id for r in store.list_summaries("ws-alpha", search="ORD-NEW")] == ["TK-SYNC-001"]

    # Delete directly and verify trigger cleans up FTS5
    conn = store._conn()
    with conn:
        conn.execute("DELETE FROM tickets WHERE ticket_id = ?", ("TK-SYNC-001",))
    assert store.list_summaries("ws-alpha", search="bouquet") == []
    conn.execute("INSERT INTO tickets_fts(tickets_fts) VALUES ('integrity-check')")


# ------------------------------------------------------------------ 4. Zero JSON deserialization regression
def test_list_staff_tickets_performs_zero_json_deserializations():
    store = TicketStore(":memory:")
    service = TicketService(store=store)
    base = datetime(2026, 1, 1, tzinfo=UTC)
    for i in range(15):
        store.save(
            _make_ticket(
                f"TK-ZERO-{i:03d}",
                "ws-alpha",
                status=TicketStatus.OPEN if i % 2 == 0 else TicketStatus.IN_PROGRESS,
                priority=Priority.URGENT if i % 3 == 0 else Priority.NORMAL,
                summary=f"Ticket số {i} giao hàng",
                created_at=base + timedelta(minutes=i),
            )
        )

    app.dependency_overrides[get_service] = lambda: service
    try:
        client = TestClient(app)
        with patch.object(Ticket, "model_validate_json", wraps=Ticket.model_validate_json) as spy:
            resp = client.get(
                "/api/v1/staff/tickets",
                params={"status": "open", "priority": "urgent", "search": "giao", "limit": 10, "offset": 0},
                headers={"X-Workspace-ID": "ws-alpha"},
            )
            assert resp.status_code == 200
            payload = resp.json()
            assert payload["total"] > 0
            assert len(payload["tickets"]) == payload["total"]
            assert payload["counts"]["open"] == payload["total"]
            assert spy.call_count == 0

            # Detail endpoint still reads full Ticket from canonical body (including history)
            detail_resp = client.get(
                "/api/v1/staff/tickets/TK-ZERO-000",
                headers={"X-Workspace-ID": "ws-alpha"},
            )
            assert detail_resp.status_code == 200
            assert len(detail_resp.json()["ticket"]["history"]) == 1
            assert spy.call_count == 1
    finally:
        app.dependency_overrides.clear()


def test_dashboard_ticket_counts_perform_zero_json_deserializations():
    store = TicketStore(":memory:")
    store.save(_make_ticket("TK-D-1", "ws-alpha", status=TicketStatus.OPEN, priority=Priority.URGENT))
    store.save(_make_ticket("TK-D-2", "ws-alpha", status=TicketStatus.OPEN, priority=Priority.HIGH))
    store.save(_make_ticket("TK-D-3", "ws-alpha", status=TicketStatus.RESOLVED, priority=Priority.HIGH))
    store.save(_make_ticket("TK-D-4", "ws-beta", status=TicketStatus.CLOSED, priority=Priority.LOW))

    with patch.object(Ticket, "model_validate_json", wraps=Ticket.model_validate_json) as spy:
        counts = store.count_by_status_and_priority("ws-alpha")
        assert counts == {
            "total": 3,
            "by_status": {"open": 2, "resolved": 1},
            "by_priority": {"urgent": 1, "high": 2},
        }
        assert spy.call_count == 0
