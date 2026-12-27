"""Shared Valkey client creation and string decoding helpers."""

from __future__ import annotations

import logging
from typing import Any

import valkey

logger = logging.getLogger(__name__)


def decode_valkey_str(value: Any) -> str:
    """Normalize bytes or str values returned by Valkey clients to str."""
    if isinstance(value, bytes):
        return value.decode("utf-8")
    return str(value)


def create_valkey_client(
    url: str | None,
    *,
    socket_connect_timeout: float,
    socket_timeout: float | None = None,
    caller_logger: logging.Logger | None = None,
    failure_message: str = "Failed to initialize Valkey client: %s",
) -> valkey.Valkey | None:
    """Create a fail-open Valkey client from a URL, returning None if unset or invalid."""
    cleaned_url = (url or "").strip()
    if not cleaned_url:
        return None

    resolved_socket_timeout = socket_connect_timeout if socket_timeout is None else socket_timeout
    log = caller_logger if caller_logger is not None else logger
    try:
        return valkey.Valkey.from_url(
            cleaned_url,
            decode_responses=True,
            socket_connect_timeout=socket_connect_timeout,
            socket_timeout=resolved_socket_timeout,
        )
    except Exception as exc:
        log.warning(failure_message, exc, exc_info=True)
        return None
