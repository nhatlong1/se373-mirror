"""Shared trace status enum used across write-side tracers and read-side aggregation."""

from __future__ import annotations

from enum import StrEnum


class TraceStatus(StrEnum):
    SUCCESS = "success"
    DEGRADED = "degraded"
    FLAGGED = "flagged"
    PENDING_REVIEW = "pending_review"
    ERROR = "error"
