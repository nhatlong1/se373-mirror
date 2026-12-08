import os
import shutil

import pytest

from observability.storage import (
    get_workspace_traces,
    save_run_trace,
)


@pytest.fixture
def temp_trace_dir(tmp_path):
    trace_dir = tmp_path / "traces"
    trace_dir.mkdir()
    yield str(trace_dir)
    if trace_dir.exists():
        shutil.rmtree(trace_dir)


def test_save_and_read_own_traces(temp_trace_dir):
    trace_data = {
        "run_id": "florist-run-001",
        "workspace_id": "moc-mien-florist",
        "conversation_id": "conv-001",
        "order": {"order_id": "MM-101", "card": "9704151234567890"},
    }

    file_path = save_run_trace(
        workspace_id="moc-mien-florist",
        trace_data=trace_data,
        base_dir=temp_trace_dir,
    )

    assert os.path.exists(file_path)
    assert "moc-mien-florist" in file_path

    # Read back own traces
    traces = get_workspace_traces(
        requester_workspace_id="moc-mien-florist",
        target_workspace_id="moc-mien-florist",
        base_dir=temp_trace_dir,
    )
    assert len(traces) == 1
    assert traces[0]["run_id"] == "florist-run-001"
    # Verify PII was masked automatically before writing (model alias or canonical token)
    assert traces[0]["order"]["card"] in ("[REDACTED_CARD]", "[TÀI KHOẢN]")


def test_cross_workspace_isolation_denial(temp_trace_dir):
    # Save a trace for iron-viet-fitness
    gym_trace = {
        "run_id": "gym-run-999",
        "workspace_id": "iron-viet-fitness",
        "conversation_id": "conv-gym-01",
        "booking_id": "GYM-BK04",
    }
    save_run_trace(
        workspace_id="iron-viet-fitness",
        trace_data=gym_trace,
        base_dir=temp_trace_dir,
    )

    # Owner can read
    gym_records = get_workspace_traces(
        requester_workspace_id="iron-viet-fitness",
        target_workspace_id="iron-viet-fitness",
        base_dir=temp_trace_dir,
    )
    assert len(gym_records) == 1

    # Cross-tenant read must be strictly blocked with PermissionError
    with pytest.raises(PermissionError) as exc_info:
        get_workspace_traces(
            requester_workspace_id="moc-mien-florist",
            target_workspace_id="iron-viet-fitness",
            base_dir=temp_trace_dir,
        )

    assert "Access Denied: Cross-workspace trace access is strictly forbidden" in str(
        exc_info.value
    )
