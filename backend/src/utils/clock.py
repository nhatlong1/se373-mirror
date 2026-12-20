"""The current time in a business's own timezone (the `timezone` field of its GET /meta).

Dates the customer gives ("mai", "20/03", "9h sáng") are about the business's local calendar, not the server's:
a server running in UTC would otherwise still be on "yesterday" between 00:00 and 07:00 in Vietnam.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from business_api.contract import BusinessMeta

logger = logging.getLogger(__name__)

DEFAULT_TIMEZONE: str = BusinessMeta.model_fields["timezone"].default


def business_tz(timezone: str | None) -> tzinfo:
    """ZoneInfo for `timezone`; the contract default for an unknown name, UTC only if no tz data exists at all."""
    for name in (timezone, DEFAULT_TIMEZONE):
        if not name:
            continue
        try:
            return ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError):
            logger.warning("Unknown timezone %r, trying the next fallback", name)
    return UTC


def business_now(timezone: str | None, now: datetime | None = None) -> datetime:
    """Timezone-aware current time of the business. `now` (tests / a fixed clock) is converted, not replaced;
    a naive `now` is taken as already being business-local time."""
    tz = business_tz(timezone)
    if now is None:
        return datetime.now(tz)
    return now.replace(tzinfo=tz) if now.tzinfo is None else now.astimezone(tz)
