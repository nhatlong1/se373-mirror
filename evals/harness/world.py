"""Script that rebuilds the state before EVERY case (de_tai_03 §2.2, §6.1).

A `World` is all the writable state a case can touch, built fresh from scratch:

  * Simulated business API : in-memory SQLite Store reloaded from data.json, then `setup.api` applied
                             (simulated time, extra orders/bookings/requests, simulated faults) through /_admin/* itself.
  * Tickets                : in-memory TicketStore + a simulated clock (can jump 2 hours / 25 hours).
  * Conversation checkpoint: the case's own temp folder (SQLite checkpoint + pending_actions.db).
  * Knowledge base         : handled by evals.harness.kb (needs Qdrant/S3, kept separate because it needs infrastructure).

Worlds share NOTHING: two cases run one after the other cannot see each other. `fingerprint()` lets us verify
that (test_harness.py).
"""

from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient
from schemas.ticket import TicketDraft, TicketStatus
from tools.api_client import BusinessApiClient
from utils.text import mask_phones

from evals.harness import config  # noqa: F401  (đặt sys.path)
from evals.schemas import CaseSetup
from mock_apis.app import create_app
from mock_apis.store import Store
from tools import (
    ConfirmationGate,
    IdentityGuard,
    PendingActionStore,
    TicketService,
    TicketStore,
    ToolService,
    TurnContext,
    Workspace,
)

CLOCK_START = datetime(2026, 10, 16, 1, 0, tzinfo=UTC)  # = 08:00 giờ VN của tiệm hoa trong data.json


class FakeClock:
    def __init__(self, start: datetime = CLOCK_START) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta: float) -> None:
        self.now += timedelta(**delta)


@dataclass
class World:
    workspace: str
    store: Store
    http: TestClient
    api: BusinessApiClient
    service: ToolService
    tickets: TicketService
    clock: FakeClock
    tmp: Path
    setup: CaseSetup | None = None
    _closers: list[Callable[[], None]] = field(default_factory=list)

    # ------------------------------------------------------------------ truy cập
    def api_state(self) -> dict[str, Any]:
        return self.http.get("/_admin/state").json()

    def fingerprint(self) -> str:
        """Hash all API + ticket data: two worlds built from the same setup must have the same fingerprint."""
        payload = {
            "api": self.api_state(),
            "tickets": sorted(
                t.model_dump_json() for t in self.tickets.store.list_for_workspace(self.workspace, limit=1000)
            )
            if hasattr(self.tickets.store, "list_for_workspace")
            else [],
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()[:16]

    def ctx(
        self, conversation_id: str = "eval", turn_id: int = 1, message: str = "", run_id: str = "run"
    ) -> TurnContext:
        return TurnContext(self.workspace, conversation_id, turn_id, message, run_id)

    def memory_db(self, name: str = "checkpoint") -> Path:
        return self.tmp / f"{name}.db"

    def close(self) -> None:
        for fn in reversed(self._closers):
            try:
                fn()
            except Exception:  # noqa: BLE001, S110
                pass
        self._closers.clear()
        shutil.rmtree(self.tmp, ignore_errors=True)


def apply_api_setup(http: TestClient, setup: CaseSetup | None) -> None:
    """Load the case's initial API state via /_admin/load and /_admin/faults."""
    http.post("/_admin/reset").raise_for_status()  # luôn về đúng data.json trước
    http.delete("/_admin/faults").raise_for_status()
    if not setup or not setup.api:
        return
    patch = {k: v for k, v in setup.api.model_dump(exclude={"faults"}).items() if v}
    if patch:
        http.post("/_admin/load", json=patch).raise_for_status()
    for fault in setup.api.faults:
        http.post("/_admin/faults", json=fault).raise_for_status()


def reset_external_api(base_url: str, setup: CaseSetup | None) -> None:
    """Rebuild the state of a simulated API running as a separate service (python -m mock_apis ...)."""
    httpx.post(f"{base_url}/_admin/reset", timeout=10).raise_for_status()
    httpx.delete(f"{base_url}/_admin/faults", timeout=10).raise_for_status()
    if setup and setup.api:
        patch = {k: v for k, v in setup.api.model_dump(exclude={"faults"}).items() if v}
        if patch:
            httpx.post(f"{base_url}/_admin/load", json=patch, timeout=10).raise_for_status()
        for fault in setup.api.faults:
            httpx.post(f"{base_url}/_admin/faults", json=fault, timeout=10).raise_for_status()


def seed_tickets(tickets: TicketService, clock: FakeClock, workspace: str, setup: CaseSetup | None) -> list[str]:
    """Create pre-existing tickets, each 'age_hours hours ago', then reset the clock to now. Returns the list of ticket_ids."""
    if not setup or not setup.tickets:
        return []
    now = clock.now
    ids = []
    for seed in sorted(setup.tickets, key=lambda s: -s.age_hours):
        clock.now = now - timedelta(hours=seed.age_hours)
        draft = TicketDraft(
            category=seed.category,
            priority=seed.priority,
            priority_reason=seed.priority_reason,
            summary=seed.summary,
            details=seed.details or seed.summary,
            related_order_or_booking=seed.related_order_or_booking or None,
        )
        res = tickets.create_ticket(TurnContext(workspace, "seed", 1, "", "seed"), seed.phone, draft)
        ticket_id = res.data["ticket"]["ticket_id"]
        ids.append(ticket_id)
        if seed.staff_status:
            # staff đi đúng đường: open -> in_progress -> ... ; chỉ cần tới trạng thái yêu cầu
            for step in _path_to(TicketStatus(seed.staff_status)):
                tickets.staff_update(workspace, ticket_id, status=step)
    clock.now = now
    return ids


def _path_to(target: TicketStatus) -> list[TicketStatus]:
    S = TicketStatus  # noqa: N806
    return {
        S.OPEN: [],
        S.IN_PROGRESS: [S.IN_PROGRESS],
        S.WAITING_CUSTOMER: [S.IN_PROGRESS, S.WAITING_CUSTOMER],
        S.RESOLVED: [S.IN_PROGRESS, S.RESOLVED],
        S.CLOSED: [S.IN_PROGRESS, S.RESOLVED, S.CLOSED],
    }[target]


def build_world(workspace: str, setup: CaseSetup | None = None, *, tmp_root: Path | None = None) -> World:
    """Build a clean world for one case. Call `world.close()` after the case."""
    tmp = Path(tempfile.mkdtemp(prefix=f"eval-{workspace}-", dir=tmp_root))
    store = Store(workspace, ":memory:")
    http = TestClient(create_app(workspace, store))
    apply_api_setup(http, setup)
    api = BusinessApiClient("http://testserver", http_client=http, backoff_seconds=0)
    gate = ConfirmationGate(PendingActionStore(tmp / "pending_actions.db"))
    service = ToolService(Workspace(workspace, api, store.meta), gate, IdentityGuard())
    clock = FakeClock()
    tickets = TicketService(TicketStore(":memory:"), clock=clock, mask=mask_phones)
    seed_tickets(tickets, clock, workspace, setup)
    world = World(workspace, store, http, api, service, tickets, clock, tmp, setup)
    world._closers.extend([http.close, service.gate.store.close, service.guard.close, tickets.store.close, store.close])
    return world
