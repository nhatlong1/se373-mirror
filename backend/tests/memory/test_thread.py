"""Unit tests for deterministic thread_id generation and tenant isolation enforcement."""

import pytest

from memory.thread import assert_tenant_access, build_thread_id, parse_thread_id


def test_build_thread_id_valid():
    thread_id = build_thread_id("moc-mien-florist", "session-12345")
    assert thread_id == "moc-mien-florist:session-12345"


def test_build_thread_id_strips_whitespace():
    thread_id = build_thread_id("  iron-viet-fitness  ", "  conv-abc  ")
    assert thread_id == "iron-viet-fitness:conv-abc"


def test_build_thread_id_empty_raises():
    with pytest.raises(ValueError, match="workspace_id cannot be empty"):
        build_thread_id("", "conv-123")
    with pytest.raises(ValueError, match="conversation_id cannot be empty"):
        build_thread_id("moc-mien-florist", "  ")


def test_build_thread_id_colon_in_workspace_raises():
    with pytest.raises(ValueError, match="workspace_id cannot contain colon"):
        build_thread_id("workspace:invalid", "conv-123")


def test_parse_thread_id_valid():
    ws, conv = parse_thread_id("moc-mien-florist:conv-999")
    assert ws == "moc-mien-florist"
    assert conv == "conv-999"


def test_parse_thread_id_with_nested_colons_in_conv():
    # If conversation_id itself contains a colon or UUID
    ws, conv = parse_thread_id("iron-viet-fitness:user:session:1")
    assert ws == "iron-viet-fitness"
    assert conv == "user:session:1"


def test_parse_thread_id_invalid_format():
    with pytest.raises(ValueError, match="Invalid thread_id format"):
        parse_thread_id("moc-mien-florist")
    with pytest.raises(ValueError, match="Invalid thread_id format"):
        parse_thread_id(":conv-123")
    with pytest.raises(ValueError, match="Invalid thread_id format"):
        parse_thread_id("moc-mien-florist:")


def test_assert_tenant_access_allowed():
    thread_id = "moc-mien-florist:conv-001"
    # Should not raise
    assert_tenant_access(thread_id, "moc-mien-florist")


def test_assert_tenant_access_denied_raises_permission_error():
    thread_id = "moc-mien-florist:conv-001"
    with pytest.raises(
        PermissionError, match="Cross-workspace state access is strictly forbidden"
    ):
        assert_tenant_access(thread_id, "iron-viet-fitness")


def test_assert_tenant_access_empty_requester_raises():
    thread_id = "moc-mien-florist:conv-001"
    with pytest.raises(PermissionError, match="Requester workspace_id cannot be empty"):
        assert_tenant_access(thread_id, "")
