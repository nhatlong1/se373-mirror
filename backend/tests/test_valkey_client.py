"""Unit tests for shared Valkey client setup and string decoding helpers."""

from __future__ import annotations

import logging
from unittest.mock import MagicMock, patch

import pytest

from services.messenger_queue import MessengerJobQueue
from services.valkey_client import create_valkey_client, decode_valkey_str


def test_decode_valkey_str_handles_bytes_str_and_non_string_values() -> None:
    assert decode_valkey_str(b"hello") == "hello"
    assert decode_valkey_str("ti\u1ebfng vi\u1ec7t".encode()) == "ti\u1ebfng vi\u1ec7t"
    assert decode_valkey_str("already-str") == "already-str"
    assert decode_valkey_str(42) == "42"
    assert decode_valkey_str(3.5) == "3.5"
    assert decode_valkey_str(None) == "None"


@pytest.mark.parametrize("raw_url", [None, "", "   ", "\t\n"])
def test_create_valkey_client_returns_none_without_warning_for_empty_url(
    raw_url: str | None,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caller_logger = logging.getLogger("tests.valkey_client.empty")
    with (
        caplog.at_level(logging.WARNING),
        patch("services.valkey_client.valkey.Valkey.from_url") as mock_from_url,
    ):
        client = create_valkey_client(
            raw_url,
            socket_connect_timeout=0.5,
            caller_logger=caller_logger,
            failure_message="Should not log: %s",
        )

    assert client is None
    mock_from_url.assert_not_called()
    assert caplog.records == []


def test_create_valkey_client_strips_url_and_applies_default_and_override_timeouts() -> None:
    sentinel = object()
    with patch("services.valkey_client.valkey.Valkey.from_url", return_value=sentinel) as mock_from_url:
        client = create_valkey_client("  valkey://127.0.0.1:6379/0  ", socket_connect_timeout=0.5)

    assert client is sentinel
    mock_from_url.assert_called_once_with(
        "valkey://127.0.0.1:6379/0",
        decode_responses=True,
        socket_connect_timeout=0.5,
        socket_timeout=0.5,
    )

    with patch("services.valkey_client.valkey.Valkey.from_url", return_value=sentinel) as mock_from_url:
        client = create_valkey_client(
            "valkey://127.0.0.1:6379/1",
            socket_connect_timeout=0.5,
            socket_timeout=2.5,
        )

    assert client is sentinel
    mock_from_url.assert_called_once_with(
        "valkey://127.0.0.1:6379/1",
        decode_responses=True,
        socket_connect_timeout=0.5,
        socket_timeout=2.5,
    )


def test_create_valkey_client_logs_warning_with_exc_info_on_caller_logger_for_invalid_url(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caller_logger = logging.getLogger("tests.valkey_client.invalid")
    with caplog.at_level(logging.WARNING, logger=caller_logger.name):
        client = create_valkey_client(
            "not-a-valid-scheme://bad",
            socket_connect_timeout=0.5,
            caller_logger=caller_logger,
            failure_message="Failed to initialize custom Valkey client: %s",
        )

    assert client is None
    assert len(caplog.records) == 1
    record = caplog.records[0]
    assert record.name == caller_logger.name
    assert record.levelno == logging.WARNING
    assert "Failed to initialize custom Valkey client:" in record.getMessage()
    assert record.exc_info is not None


def test_create_valkey_client_defaults_to_module_logger_when_caller_logger_omitted(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING, logger="services.valkey_client"):
        client = create_valkey_client("not-a-valid-scheme://bad", socket_connect_timeout=0.5)

    assert client is None
    assert any(
        r.name == "services.valkey_client" and r.levelno == logging.WARNING and r.exc_info is not None
        for r in caplog.records
    )


def test_messenger_queue_init_valkey_closes_cmd_client_if_consumer_client_fails() -> None:
    cmd_client = MagicMock()
    queue = MessengerJobQueue(valkey_url="valkey://127.0.0.1:6379/0", worker_concurrency=1)

    with patch("services.messenger_queue.create_valkey_client", side_effect=[cmd_client, None]) as mock_create:
        initialized = queue._init_valkey()

    assert initialized is False
    assert mock_create.call_count == 2
    cmd_client.close.assert_called_once()
