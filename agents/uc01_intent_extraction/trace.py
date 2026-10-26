"""Minimal structured trace for audit/debugging. Avoid storing secrets."""

from datetime import datetime, timezone
from typing import Any


def trace_event(events: list[dict[str, Any]], node: str, **fields) -> None:
    events.append({"timestamp": datetime.now(timezone.utc).isoformat(), "node": node, **fields})
