"""Minimal trace for auditing and debugging. Phone numbers are masked in all strings before being logged."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from utils.text import mask_phones


def _mask(value: Any) -> Any:
    if isinstance(value, str):
        return mask_phones(value)
    if isinstance(value, dict):
        return {k: _mask(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_mask(v) for v in value]
    return value


def trace_event(events: list[dict[str, Any]], node: str, **fields) -> None:
    events.append(
        {"timestamp": datetime.now(UTC).isoformat(), "node": node, **_mask(fields)}
    )
