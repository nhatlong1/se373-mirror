"""Tests verifying ConversationMemoryManager state save, load, and thread isolation."""

from langchain_core.messages import AIMessage, HumanMessage

from memory.checkpoint import close_checkpointer
from memory.manager import ConversationMemoryManager
from memory.sanitizer import scan_for_unmasked_pii
from memory.state import ConversationState


def test_manager_save_and_load_state(tmp_path):
    db_file = tmp_path / "test_memory.db"
    manager = ConversationMemoryManager("moc-mien-florist", db_path=db_file)

    state = ConversationState(
        workspace_id="moc-mien-florist",
        conversation_id="conv-101",
        primary_intent="order_status",
        verified_info={"order_code": "MM10131", "customer_name": "Quách Yến Thảo"},
        next_step="Hỏi giờ giao hàng",
        turn_count=2,
    )
    messages = [
        HumanMessage(content="Đơn MM10131 giao tới đâu rồi?"),
        AIMessage(content="Dạ đơn của chị đang được giao ạ."),
    ]

    saved = manager.save_state("conv-101", state, messages=messages)
    assert saved.primary_intent == "order_status"
    assert saved.verified_info["order_code"] == "MM10131"

    # Reload
    loaded = manager.load_state("conv-101")
    assert loaded.primary_intent == "order_status"
    assert loaded.verified_info["order_code"] == "MM10131"
    assert loaded.verified_info["customer_name"] == "Quách Yến Thảo"
    assert loaded.turn_count == 2

    loaded_msgs = manager.load_messages("conv-101")
    assert len(loaded_msgs) == 2
    assert loaded_msgs[0].content == "Đơn MM10131 giao tới đâu rồi?"

    close_checkpointer("moc-mien-florist")


def test_manager_restart_simulation(tmp_path):
    """Simulate server restart by shutting down process/manager and opening fresh instance."""
    db_file = tmp_path / "restart.db"

    # Process 1 (before restart)
    mgr1 = ConversationMemoryManager("moc-mien-florist", db_path=db_file)
    state1 = ConversationState(
        workspace_id="moc-mien-florist",
        conversation_id="conv-restart-01",
        primary_intent="order_status",
        verified_info={"order_code": "MM10131", "phone": "0393826437"},
        turn_count=1,
    )
    mgr1.save_state("conv-restart-01", state1)
    close_checkpointer("moc-mien-florist")

    # Process 2 (after simulated crash / restart)
    mgr2 = ConversationMemoryManager("moc-mien-florist", db_path=db_file)
    recovered = mgr2.load_state("conv-restart-01")

    assert recovered.primary_intent == "order_status"
    assert recovered.verified_info["order_code"] == "MM10131"
    assert recovered.verified_info["phone"] == "0393826437"
    assert recovered.turn_count == 1

    close_checkpointer("moc-mien-florist")


def test_manager_cross_workspace_isolation(tmp_path):
    db1 = tmp_path / "ws1.db"
    db2 = tmp_path / "ws2.db"

    mgr1 = ConversationMemoryManager("moc-mien-florist", db_path=db1)
    mgr2 = ConversationMemoryManager("iron-viet-fitness", db_path=db2)

    # State in ws1
    state1 = ConversationState(
        workspace_id="moc-mien-florist",
        conversation_id="conv-shared-id",
        primary_intent="order_status",
        verified_info={"order_code": "MM10131"},
    )
    mgr1.save_state("conv-shared-id", state1)

    # State in ws2 with same conversation_id
    state2 = ConversationState(
        workspace_id="iron-viet-fitness",
        conversation_id="conv-shared-id",
        primary_intent="membership_inquiry",
        verified_info={"member_code": "GYM888"},
    )
    mgr2.save_state("conv-shared-id", state2)

    # Load from each - no leakage!
    loaded1 = mgr1.load_state("conv-shared-id")
    loaded2 = mgr2.load_state("conv-shared-id")

    assert loaded1.verified_info == {"order_code": "MM10131"}
    assert loaded2.verified_info == {"member_code": "GYM888"}

    close_checkpointer("moc-mien-florist")
    close_checkpointer("iron-viet-fitness")


def test_manager_has_and_clear_state(tmp_path):
    db_file = tmp_path / "clear_test.db"
    mgr = ConversationMemoryManager("moc-mien-florist", db_path=db_file)

    assert not mgr.has_state("conv-temp")

    mgr.save_state(
        "conv-temp",
        ConversationState(
            workspace_id="moc-mien-florist",
            conversation_id="conv-temp",
            primary_intent="general_inquiry",
            verified_info={"item": "hoa hồng"},
        ),
    )
    assert mgr.has_state("conv-temp")

    mgr.clear_state("conv-temp")
    assert not mgr.has_state("conv-temp")
    assert mgr.load_state("conv-temp").primary_intent is None

    close_checkpointer("moc-mien-florist")


def test_manager_monotonic_checkpoint_id(tmp_path):
    """Verify that multiple saves within the same millisecond have strictly increasing checkpoint_ids."""
    db_file = tmp_path / "monotonic.db"
    mgr = ConversationMemoryManager("moc-mien-florist", db_path=db_file)

    state = ConversationState(
        workspace_id="moc-mien-florist",
        conversation_id="conv-monotonic",
        primary_intent="order_status",
    )

    # Save rapidly in a loop
    for i in range(10):
        state.turn_count = i + 1
        mgr.save_state("conv-monotonic", state)

    # Load state should return the last saved state (turn_count == 10)
    latest_state = mgr.load_state("conv-monotonic")
    assert latest_state.turn_count == 10

    close_checkpointer("moc-mien-florist")


def test_manager_zero_unmasked_pii_in_saved_state(tmp_path):
    db_file = tmp_path / "pii_test.db"
    mgr = ConversationMemoryManager("moc-mien-florist", db_path=db_file)

    sensitive_state = ConversationState(
        workspace_id="moc-mien-florist",
        conversation_id="conv-pii",
        verified_info={
            "cccd": "079201012345",
            "card": "9704151234567890",
            "phone": "0901234567",
        },
        metadata={"token": "sk-proj-supersecretkey1234567890"},
    )
    msgs = [HumanMessage(content="Mật khẩu của tôi là pass123456 và OTP: 998877")]

    saved = mgr.save_state("conv-pii", sensitive_state, messages=msgs)
    dumped = saved.model_dump()

    violations = scan_for_unmasked_pii(dumped)
    assert violations == []
    assert saved.verified_info["cccd"] in ("[REDACTED_CCCD]", "[CCCD]")
    assert saved.verified_info["card"] in ("[REDACTED_CARD]", "[TÀI KHOẢN]")
    assert saved.verified_info["phone"] == "0901234567"
    assert saved.metadata["token"] in ("[REDACTED_SECRET]", "[BÍ MẬT]")

    close_checkpointer("moc-mien-florist")


def test_save_state_incremental_sanitization_skips_unchanged_and_catches_edits(tmp_path, monkeypatch):
    from unittest.mock import MagicMock, patch

    from langchain_core.messages import BaseMessage

    import memory.sanitizer as sanitizer_mod
    import security.hook as sec_hook_mod
    import security.pii_mask as sec_pii_mod
    from utils.pii_mask import clear_pii_caches

    clear_pii_caches()
    db_file = tmp_path / "incremental.db"

    sanitize_msg_calls = 0
    mask_msg_calls = 0
    orig_sanitize_message = sanitizer_mod.sanitize_message
    orig_mask_payload = sec_pii_mod.mask_sensitive_payload

    def _spy_sanitize_message(msg):
        nonlocal sanitize_msg_calls
        sanitize_msg_calls += 1
        return orig_sanitize_message(msg)

    def _spy_mask_payload(data, *args, **kwargs):
        nonlocal mask_msg_calls
        if isinstance(data, BaseMessage):
            mask_msg_calls += 1
        return orig_mask_payload(data, *args, **kwargs)

    with (
        patch("utils.pii_mask._predict_spans_cached", side_effect=ConnectionError("offline")),
        patch.object(sanitizer_mod, "sanitize_message", side_effect=_spy_sanitize_message),
        patch.object(sec_pii_mod, "mask_sensitive_payload", side_effect=_spy_mask_payload),
        patch.object(sec_hook_mod, "mask_sensitive_payload", side_effect=_spy_mask_payload),
    ):
        mgr = ConversationMemoryManager("moc-mien-florist", db_path=db_file)
        state = ConversationState(
            workspace_id="moc-mien-florist",
            conversation_id="conv-inc",
            primary_intent="order_status",
            verified_info={"order_code": "MM10131", "phone": "0393826437"},
        )

        # 5 turns x 2 new messages = 10 unique messages -> exactly 10 message passes
        for turn in range(1, 6):
            history = mgr.load_messages("conv-inc")
            history.append(HumanMessage(content=f"Turn {turn}: SĐT 0901234567"))
            history.append(AIMessage(content=f"Turn {turn}: phản hồi an toàn"))
            state.turn_count = turn
            mgr.save_state("conv-inc", state, messages=history, run_id=f"run-{turn}")

        assert sanitize_msg_calls == 0
        assert mask_msg_calls == 10

        # Re-saving identical unchanged history performs 0 additional message passes
        unchanged = mgr.load_messages("conv-inc")
        mgr.save_state("conv-inc", state, messages=unchanged, run_id="run-noop")
        assert mask_msg_calls == 10

        # In-place reply replacement (like orchestrator _replace_reply) triggers sanitization on modified msg
        edited = list(unchanged)
        edited[-1] = AIMessage(content="Cập nhật mới: CCCD 079201012345 và OTP: 998877")
        mgr.save_state("conv-inc", state, messages=edited, run_id="run-edit")
        assert mask_msg_calls == 11

        reloaded = mgr.load_messages("conv-inc")
        assert "079201012345" not in str(reloaded[-1].content)
        assert "998877" not in str(reloaded[-1].content)
        assert scan_for_unmasked_pii([str(m.content) for m in reloaded]) == []

        # Fresh manager instance (simulated restart) recovers digests from SQLite metadata
        close_checkpointer("moc-mien-florist")
        mgr2 = ConversationMemoryManager("moc-mien-florist", db_path=db_file)
        reloaded_after_restart = mgr2.load_messages("conv-inc")
        mgr2.save_state("conv-inc", state, messages=reloaded_after_restart, run_id="run-post-restart")
        assert mask_msg_calls == 11

        # Even if online PII-Tracer misses spans, EXTRA_PATTERNS backstop still protects SQLite
        # while keeping verified_info["phone"] intact
        fake_pii_client = MagicMock()
        fake_pii_client.predict.return_value = ([], None)
        monkeypatch.setattr("utils.pii_mask._get_client", lambda: fake_pii_client)
        clear_pii_caches()
        with_miss = [*reloaded_after_restart, HumanMessage(content="CCCD 079201012345 thẻ 9704151234567890")]
        saved_state = mgr2.save_state("conv-inc", state, messages=with_miss, run_id="run-backstop")
        assert saved_state.verified_info["phone"] == "0393826437"
        final_msgs = mgr2.load_messages("conv-inc")
        assert "079201012345" not in str(final_msgs[-1].content)
        assert "9704151234567890" not in str(final_msgs[-1].content)

        close_checkpointer("moc-mien-florist")
    clear_pii_caches()


def test_redacting_checkpointer_preserves_sanitized_message_digests_with_long_digit_runs(tmp_path):
    """SHA-256 digests in metadata['sanitized_message_digests'] must not be corrupted by PII regexes."""
    from typing import Any, cast

    from langgraph.checkpoint.base import Checkpoint, CheckpointMetadata

    from memory.checkpoint import _SANITIZED_DIGESTS_META_KEY as CHECKPOINT_KEY
    from memory.manager import _SANITIZED_DIGESTS_META_KEY as MANAGER_KEY

    assert CHECKPOINT_KEY == MANAGER_KEY == "sanitized_message_digests"

    db_file = tmp_path / "digest_preserve.db"
    mgr = ConversationMemoryManager("moc-mien-florist", db_path=db_file)
    config = mgr.get_config("conv-digest-preserve")
    digit_heavy_digest = ("a" * 51) + "2541122516634"
    checkpoint: Checkpoint = {
        "v": 1,
        "ts": "2026-12-26T00:00:00+00:00",
        "id": "chk-20261226000000000001-abcdef",
        "channel_values": {"messages": []},
        "channel_versions": {"messages": 1},
        "versions_seen": {},
        "updated_channels": None,
    }
    metadata: dict[str, Any] = {
        "source": "memory_manager",
        "workspace_id": "moc-mien-florist",
        "conversation_id": "conv-digest-preserve",
        MANAGER_KEY: [digit_heavy_digest],
    }
    mgr.checkpointer.put(config, checkpoint, cast(CheckpointMetadata, metadata), {"messages": 1})

    loaded = mgr.checkpointer.get_tuple(config)
    assert loaded is not None
    assert loaded.metadata is not None
    assert loaded.metadata.get(MANAGER_KEY) == [digit_heavy_digest]
    close_checkpointer("moc-mien-florist")


def test_session_scope_caches_single_get_tuple_and_returns_defensive_copies(tmp_path):
    """Inside session_scope, read methods hit get_tuple once and return defensive copies."""
    from unittest.mock import patch

    from langgraph.checkpoint.sqlite import SqliteSaver

    from memory.manager import ConversationSnapshot

    db_file = tmp_path / "scope_cache.db"
    mgr = ConversationMemoryManager("moc-mien-florist", db_path=db_file)
    mgr.save_state(
        "conv-scope-1",
        ConversationState(
            workspace_id="moc-mien-florist",
            conversation_id="conv-scope-1",
            primary_intent="order_status",
            verified_info={"order_code": "MM10131", "nested": {"k": "v"}},
            next_step="follow_up",
            turn_count=2,
            metadata={"source": "widget"},
        ),
        messages=[
            HumanMessage(content="Đơn MM10131 tới đâu rồi?"),
            AIMessage(content="Dạ đơn đang giao ạ."),
        ],
    )

    orig_get_tuple = SqliteSaver.get_tuple
    calls = 0

    def _counting_get_tuple(self, config):
        nonlocal calls
        calls += 1
        return orig_get_tuple(self, config)

    with patch.object(SqliteSaver, "get_tuple", _counting_get_tuple):
        with mgr.session_scope("conv-scope-1"):
            assert mgr.has_state("conv-scope-1") is True
            s1 = mgr.load_state("conv-scope-1")
            m1 = mgr.load_messages("conv-scope-1")
            snap = mgr.load_snapshot("conv-scope-1")
            assert isinstance(snap, ConversationSnapshot)
            assert calls == 1

            # Mutate returned objects aggressively; subsequent reads in same scope must be unaffected.
            s1.primary_intent = "mutated"
            s1.verified_info["order_code"] = "CORRUPTED"
            s1.verified_info["nested"]["k"] = "corrupted"
            s1.metadata["source"] = "mutated"
            m1.append(HumanMessage(content="injected"))
            snap.state.turn_count = 999
            snap.messages.clear()

            s2 = mgr.load_state("conv-scope-1")
            m2 = mgr.load_messages("conv-scope-1")
            assert s2.primary_intent == "order_status"
            assert s2.verified_info == {"order_code": "MM10131", "nested": {"k": "v"}}
            assert s2.metadata == {"source": "widget"}
            assert s2.turn_count == 2
            assert len(m2) == 2
            assert calls == 1

    close_checkpointer("moc-mien-florist")


def test_session_scope_write_through_save_and_clear_without_extra_reads(tmp_path):
    """save_state and clear_state update the active snapshot immediately without extra SQLite reads."""
    from unittest.mock import patch

    from langgraph.checkpoint.sqlite import SqliteSaver

    db_file = tmp_path / "scope_write_through.db"
    mgr = ConversationMemoryManager("moc-mien-florist", db_path=db_file)

    orig_get_tuple = SqliteSaver.get_tuple
    calls = 0

    def _counting_get_tuple(self, config):
        nonlocal calls
        calls += 1
        return orig_get_tuple(self, config)

    with patch.object(SqliteSaver, "get_tuple", _counting_get_tuple):
        with mgr.session_scope("conv-wt"):
            assert mgr.has_state("conv-wt") is False
            assert mgr.load_messages("conv-wt") == []
            assert calls == 1

            saved = mgr.save_state(
                "conv-wt",
                ConversationState(
                    workspace_id="moc-mien-florist",
                    conversation_id="conv-wt",
                    primary_intent="order_create",
                    next_step="awaiting_confirmation:act-1",
                    turn_count=1,
                ),
                messages=[
                    HumanMessage(content="CCCD của tôi là 079201012345"),
                    AIMessage(content="Anh/chị xác nhận đặt đơn nhé?"),
                ],
            )
            # Mutate returned saved_state; cached snapshot must remain protected
            saved.next_step = "mutated"

            assert mgr.has_state("conv-wt") is True
            st = mgr.load_state("conv-wt")
            msgs = mgr.load_messages("conv-wt")
            assert st.next_step == "awaiting_confirmation:act-1"
            assert st.turn_count == 1
            assert len(msgs) == 2
            # Cached messages must be sanitized, never raw PII
            assert "079201012345" not in str(msgs[0].content)
            assert calls == 1

            # save_state with messages=None preserves cached messages in the snapshot
            st.next_step = None
            st.turn_count = 2
            mgr.save_state("conv-wt", st, messages=None)
            assert mgr.load_state("conv-wt").next_step is None
            assert mgr.load_state("conv-wt").turn_count == 2
            assert len(mgr.load_messages("conv-wt")) == 2
            assert calls == 1

            # clear_state resets cached snapshot immediately without extra reads
            mgr.clear_state("conv-wt")
            assert mgr.has_state("conv-wt") is False
            assert mgr.load_state("conv-wt").primary_intent is None
            assert mgr.load_state("conv-wt").turn_count == 0
            assert mgr.load_messages("conv-wt") == []
            assert calls == 1

    close_checkpointer("moc-mien-florist")


def test_session_scope_failed_put_does_not_corrupt_cached_snapshot(tmp_path):
    """If checkpointer.put raises, the active cached snapshot must not be updated with uncommitted data."""
    from unittest.mock import patch

    import pytest

    db_file = tmp_path / "scope_put_fail.db"
    mgr = ConversationMemoryManager("moc-mien-florist", db_path=db_file)
    mgr.save_state(
        "conv-fail",
        ConversationState(
            workspace_id="moc-mien-florist",
            conversation_id="conv-fail",
            primary_intent="faq",
            turn_count=1,
        ),
        messages=[HumanMessage(content="Xin chào")],
    )

    with mgr.session_scope("conv-fail"):
        assert mgr.load_state("conv-fail").turn_count == 1
        with patch.object(mgr.checkpointer, "put", side_effect=RuntimeError("disk full")):
            with pytest.raises(RuntimeError, match="disk full"):
                mgr.save_state(
                    "conv-fail",
                    ConversationState(
                        workspace_id="moc-mien-florist",
                        conversation_id="conv-fail",
                        primary_intent="order_status",
                        turn_count=2,
                    ),
                    messages=[HumanMessage(content="CCCD 079201012345")],
                )
        # Cached snapshot still reflects committed state
        assert mgr.load_state("conv-fail").turn_count == 1
        assert mgr.load_state("conv-fail").primary_intent == "faq"
        assert len(mgr.load_messages("conv-fail")) == 1
        assert mgr.load_messages("conv-fail")[0].content == "Xin chào"

    close_checkpointer("moc-mien-florist")


def test_session_scope_reentrant_and_discards_cache_on_exit(tmp_path):
    """Nested session_scope reuses the outer snapshot and exiting the outermost scope discards it."""
    from unittest.mock import patch

    from langgraph.checkpoint.sqlite import SqliteSaver

    db_file = tmp_path / "scope_reentrant.db"
    mgr = ConversationMemoryManager("moc-mien-florist", db_path=db_file)
    external_mgr = ConversationMemoryManager("moc-mien-florist", checkpointer=mgr.checkpointer)

    mgr.save_state(
        "conv-re",
        ConversationState(
            workspace_id="moc-mien-florist",
            conversation_id="conv-re",
            primary_intent="faq",
            turn_count=1,
        ),
        messages=[HumanMessage(content="Turn 1")],
    )

    orig_get_tuple = SqliteSaver.get_tuple
    calls = 0

    def _counting_get_tuple(self, config):
        nonlocal calls
        calls += 1
        return orig_get_tuple(self, config)

    with patch.object(SqliteSaver, "get_tuple", _counting_get_tuple):
        with mgr.session_scope("conv-re"):
            assert mgr.load_state("conv-re").turn_count == 1
            with mgr.session_scope("conv-re"):
                assert mgr.has_state("conv-re") is True
                assert len(mgr.load_messages("conv-re")) == 1
            # Inner scope exited, outer still active -> no extra read
            assert mgr.load_state("conv-re").turn_count == 1
            assert calls == 1

            # External write while scope is active is not visible until scope exits
            external_mgr.save_state(
                "conv-re",
                ConversationState(
                    workspace_id="moc-mien-florist",
                    conversation_id="conv-re",
                    primary_intent="order_status",
                    turn_count=5,
                ),
                messages=[HumanMessage(content="External update")],
            )
            assert mgr.load_state("conv-re").turn_count == 1

        # After outermost scope exits, direct callers and new scopes see the fresh SQLite state
        fresh = mgr.load_state("conv-re")
        assert fresh.turn_count == 5
        assert fresh.primary_intent == "order_status"

    close_checkpointer("moc-mien-florist")


def test_session_scope_isolation_across_instances_conversations_and_threads(tmp_path):
    """Cached snapshots are isolated per (manager instance, thread_id) and per execution thread."""
    import threading

    db_file = tmp_path / "scope_isolation.db"
    mgr1 = ConversationMemoryManager("moc-mien-florist", db_path=db_file)
    mgr2 = ConversationMemoryManager("moc-mien-florist", checkpointer=mgr1.checkpointer)

    mgr1.save_state(
        "conv-a",
        ConversationState(workspace_id="moc-mien-florist", conversation_id="conv-a", turn_count=1),
        messages=[HumanMessage(content="A")],
    )
    mgr1.save_state(
        "conv-b",
        ConversationState(workspace_id="moc-mien-florist", conversation_id="conv-b", turn_count=2),
        messages=[HumanMessage(content="B")],
    )

    thread_results: dict[str, int] = {}

    with mgr1.session_scope("conv-a"):
        assert mgr1.load_state("conv-a").turn_count == 1
        # Different conversation_id in same manager reads its own state
        assert mgr1.load_state("conv-b").turn_count == 2
        # Different manager instance sharing checkpointer does NOT see mgr1's scope cache
        mgr2.save_state(
            "conv-a",
            ConversationState(workspace_id="moc-mien-florist", conversation_id="conv-a", turn_count=9),
            messages=[HumanMessage(content="A-updated")],
        )
        assert mgr2.load_state("conv-a").turn_count == 9
        assert mgr1.load_state("conv-a").turn_count == 1

        # Concurrent thread calling mgr1.load_state("conv-a") has its own ContextVar and sees fresh SQLite
        def _worker():
            thread_results["turn_count"] = mgr1.load_state("conv-a").turn_count

        t = threading.Thread(target=_worker)
        t.start()
        t.join()
        assert thread_results["turn_count"] == 9

    close_checkpointer("moc-mien-florist")
