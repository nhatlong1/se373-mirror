"""Minimal structured trace for audit/debugging. Avoid storing secrets."""

from datetime import UTC, datetime
from typing import Any


def trace_event(events: list[dict[str, Any]], node: str, **fields) -> None:
    events.append({"timestamp": datetime.now(UTC).isoformat(), "node": node, **fields})
