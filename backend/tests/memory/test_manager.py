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
