"""Chạy 3 tool ghi với API giả lập THẬT của 2 tiệm (mỗi API là một server uvicorn riêng, DB tạm).

Kiểm tra DoD của P1-T5 trên dữ liệu thật:
- tool ghi cập nhật đúng database của mock API sau khi khách xác nhận;
- trước khi khách xác nhận thì database không đổi;
- đổi vào khung đã kín bị từ chối và có gợi ý từ list_available_slots;
- huỷ sát giờ / mất cọc đối chiếu policy.yaml và chuyển sang chờ duyệt;
- lượt xác nhận của khách được lưu và tra cứu được.

Cần thư mục tiemhoa/ (mặc định nằm cạnh repo, đổi bằng biến TIEMHOA_DIR). Không có thì bỏ qua.
"""

import os
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from tools.api_client import BusinessApiClient
from tools.booking import ConfirmationGate, PendingActionStore, TurnContext, build_booking_service

REPO_ROOT = Path(__file__).resolve().parents[3]
TIEMHOA = Path(os.getenv("TIEMHOA_DIR", REPO_ROOT.parent / "tiemhoa"))
MOC_MIEN_API = TIEMHOA / "moc-mien-florist" / "api"
GYM_API = TIEMHOA / "gym_center" / "api"

pytestmark = pytest.mark.skipif(
    not (MOC_MIEN_API.exists() and GYM_API.exists()),
    reason=f"Không tìm thấy API giả lập trong {TIEMHOA} (đặt biến TIEMHOA_DIR)",
)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _start_api(api_dir: Path, env: dict, db: Path):
    port = _free_port()
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ],
        cwd=api_dir,
        env={**os.environ, "PYTHONIOENCODING": "utf-8", **env},
    )
    url = f"http://127.0.0.1:{port}"
    deadline = time.time() + 30
    while time.time() < deadline:
        try:
            if httpx.get(f"{url}/health", timeout=1).status_code == 200:
                return proc, SimpleNamespace(url=url, db=db)
        except httpx.HTTPError:
            time.sleep(0.2)
    proc.terminate()
    raise RuntimeError(f"API ở {api_dir} không khởi động được")


@pytest.fixture(scope="module")
def moc_mien(tmp_path_factory):
    db = tmp_path_factory.mktemp("mocmien") / "moc_mien.db"
    env = {"DB_PATH": str(db), "MOCK_NOW": "2026-10-16T08:00:00+07:00", "API_KEY": ""}
    subprocess.run(
        [sys.executable, "scripts/init_db.py", "--db", str(db)],
        cwd=MOC_MIEN_API,
        env={**os.environ, "PYTHONIOENCODING": "utf-8", **env},
        check=True,
        capture_output=True,
    )
    proc, api = _start_api(MOC_MIEN_API, env, db)
    yield api
    proc.terminate()
    proc.wait()


@pytest.fixture(scope="module")
def gym(tmp_path_factory):
    db = tmp_path_factory.mktemp("gym") / "gym.db"
    proc, api = _start_api(
        GYM_API, {"GYM_DB_PATH": str(db), "GYM_MOCK_NOW": "2026-10-20T08:00:00"}, db
    )
    yield api
    proc.terminate()
    proc.wait()


@pytest.fixture()
def gate(tmp_path):
    return ConfirmationGate(PendingActionStore(tmp_path / "pending.db"))


def service_for(workspace_id, api, gate):
    return build_booking_service(workspace_id, gate, api=BusinessApiClient(api.url))


def query(db: Path, sql: str, *params):
    with sqlite3.connect(db) as conn:
        conn.row_factory = sqlite3.Row
        return conn.execute(sql, params).fetchone()


class Chat:
    """Mô phỏng một hội thoại: mỗi lần khách nhắn thì turn_id tăng 1."""

    def __init__(self, workspace_id, conversation_id):
        self.workspace_id, self.conversation_id, self.turn = workspace_id, conversation_id, 0

    def say(self, message):
        self.turn += 1
        return TurnContext(
            self.workspace_id, self.conversation_id, self.turn, message, f"run-{self.turn}"
        )


# ============================================================================ Mộc Miên Florist


def test_moc_mien_create_booking_writes_only_after_confirmation(moc_mien, gate):
    service = service_for("moc-mien-florist", moc_mien, gate)
    chat = Chat("moc-mien-florist", "mm-create")
    args = service.adapter.CreateArgs(
        full_name="Đỗ Thị Kiều Oanh",
        phone="0909 888 777",
        event_type="wedding",
        appointment_date="2026-10-21",
        appointment_time="09:00",
        event_date="2026-12-20",
    )
    count = "SELECT COUNT(*) AS n FROM consultations"
    before = query(moc_mien.db, count)["n"]

    asked = service.create_booking(chat.say("Đặt lịch tư vấn cưới sáng thứ Tư 21/10 lúc 9h"), args)
    assert asked.status == "confirmation_required"
    assert query(moc_mien.db, count)["n"] == before  # chưa ghi gì

    done = service.create_booking(chat.say("ok em, đặt giúp chị nha"), args)
    assert done.status == "done"
    code = done.data["consultation"]["code"]
    row = query(moc_mien.db, "SELECT * FROM consultations WHERE code = ?", code)
    assert (row["appointment_date"], row["appointment_time"], row["status"]) == (
        "2026-10-21",
        "09:00",
        "scheduled",
    )
    assert done.confirmation["customer_message"] == "ok em, đặt giúp chị nha"


def test_moc_mien_reschedule_into_full_slot_suggests_free_slots(moc_mien, gate):
    for i in (1, 2):  # lấp kín 14:00 ngày 22/10 (studio có 2 tư vấn viên mỗi khung)
        httpx.post(
            f"{moc_mien.url}/consultations",
            json={
                "customer": {"full_name": f"Khách {i}", "phone": f"091100000{i}"},
                "event_type": "party",
                "appointment_date": "2026-10-22",
                "appointment_time": "14:00",
                "event_date": "2026-11-30",
            },
        ).raise_for_status()
    service = service_for("moc-mien-florist", moc_mien, gate)
    chat = Chat("moc-mien-florist", "mm-reschedule")
    full = service.adapter.RescheduleArgs(
        booking_code="TV2003", phone="0939111222", new_date="2026-10-22", new_time="14:00"
    )
    refused = service.reschedule_booking(chat.say("Đổi lịch TV2003 sang 14h ngày 22/10"), full)
    assert refused.status == "slot_unavailable"
    assert refused.alternatives
    assert {"date": "2026-10-22", "time": "14:00"} not in [
        {"date": a["date"], "time": a["time"]} for a in refused.alternatives
    ]
    assert (
        query(moc_mien.db, "SELECT appointment_date FROM consultations WHERE code='TV2003'")[0]
        == "2026-10-18"
    )

    chosen = service.adapter.RescheduleArgs(
        booking_code="TV2003", phone="0939111222", new_date="2026-10-22", new_time="15:30"
    )
    assert (
        service.reschedule_booking(chat.say("vậy 15h30 nhé"), chosen).status
        == "confirmation_required"
    )
    done = service.reschedule_booking(chat.say("đồng ý"), chosen)
    assert done.status == "done"
    row = query(moc_mien.db, "SELECT * FROM consultations WHERE code='TV2003'")
    assert (row["appointment_date"], row["appointment_time"]) == ("2026-10-22", "15:30")


def test_moc_mien_cancel_contract_with_deposit_goes_to_approval(moc_mien, gate):
    service = service_for("moc-mien-florist", moc_mien, gate)
    chat = Chat("moc-mien-florist", "mm-cancel")
    args = service.adapter.CancelArgs(booking_code="TV2002", phone="0905678123", reason="Hoãn cưới")

    asked = service.cancel_booking(chat.say("Chị muốn huỷ hợp đồng TV2002"), args)
    assert asked.status == "confirmation_required"
    assert "0%" in asked.message and "duyệt" in asked.message  # còn 12 ngày -> mất toàn bộ cọc

    result = service.cancel_booking(chat.say("ừ huỷ đi em"), args)
    assert result.status == "pending_approval"
    assert (
        query(moc_mien.db, "SELECT status FROM consultations WHERE code='TV2002'")[0]
        == "contracted"
    )
    request = query(
        moc_mien.db,
        "SELECT status FROM service_requests WHERE ref_code='TV2002' "
        "ORDER BY rowid DESC LIMIT 1",
    )
    assert request["status"] == "pending_approval"


def test_moc_mien_wrong_phone_reveals_nothing(moc_mien, gate):
    service = service_for("moc-mien-florist", moc_mien, gate)
    args = service.adapter.CancelArgs(booking_code="TV2005", phone="0900000000")
    result = service.cancel_booking(Chat("moc-mien-florist", "mm-wrong").say("huỷ TV2005"), args)
    assert result.status == "not_found"
    assert "TV2005" not in str(result.data)
    assert gate.history("moc-mien-florist", "mm-wrong") == []


# ============================================================================ Iron Việt Fitness


def test_gym_reschedule_into_full_class_then_pick_suggestion(gym, gate):
    service = service_for("iron-viet-fitness", gym, gate)
    chat = Chat("iron-viet-fitness", "gym-reschedule")
    full = service.adapter.RescheduleArgs(
        booking_code="BKS001",
        phone="0900000001",
        new_activity_id="BOX01",
        new_start_at="2026-10-26T19:00:00",
    )
    refused = service.reschedule_booking(chat.say("Đổi BKS001 sang lớp BOX01 tối thứ Hai"), full)
    assert refused.status == "slot_unavailable"
    assert refused.alternatives and all(a["activity_type"] == "class" for a in refused.alternatives)
    assert all(
        a["activity_id"] != "BOX01" or a["start_at"] != "2026-10-26T19:00:00"
        for a in refused.alternatives
    )
    assert (
        query(gym.db, "SELECT start_at FROM bookings WHERE code='BKS001'")[0]
        == "2026-10-21T19:00:00"
    )

    pick = next(a for a in refused.alternatives if a["activity_id"] == "ZUMBA01")
    chosen = service.adapter.RescheduleArgs(
        booking_code="BKS001",
        phone="0900000001",
        new_activity_id=pick["activity_id"],
        new_start_at=pick["start_at"],
    )
    assert (
        service.reschedule_booking(chat.say("vậy lớp Zumba nhé"), chosen).status
        == "confirmation_required"
    )
    done = service.reschedule_booking(chat.say("ok"), chosen)
    assert done.status == "done"
    row = query(gym.db, "SELECT * FROM bookings WHERE code='BKS001'")
    assert (row["activity_id"], row["start_at"]) == ("ZUMBA01", "2026-10-26T19:30:00")


def test_gym_create_pt_booking(gym, gate):
    service = service_for("iron-viet-fitness", gym, gate)
    chat = Chat("iron-viet-fitness", "gym-create")
    slots = service.list_available_slots(
        service.adapter.SlotQuery(date="2026-10-22", activity_type="pt", coach_id="PT002")
    )
    assert slots.status == "ok"
    start = slots.data["available"][-1]["start_at"]
    args = service.adapter.CreateArgs(
        member_id="MB0005", phone="0900000005", activity_type="pt", coach_id="PT002", start_at=start
    )
    count = "SELECT COUNT(*) AS n FROM bookings WHERE member_id='MB0005' AND coach_id='PT002'"
    before = query(gym.db, count)["n"]
    assert (
        service.create_booking(chat.say("đặt PT với HLV PT002"), args).status
        == "confirmation_required"
    )
    assert query(gym.db, count)["n"] == before

    done = service.create_booking(chat.say("chốt"), args)
    assert done.status == "done"
    row = query(gym.db, "SELECT * FROM bookings WHERE code = ?", done.data["booking_code"])
    assert (row["status"], row["start_at"], row["fee_vnd"]) == ("confirmed", start, 400000)


def test_gym_late_pt_cancel_follows_policy_and_waits_for_approval(gym, gate):
    service = service_for("iron-viet-fitness", gym, gate)
    chat = Chat("iron-viet-fitness", "gym-late-cancel")
    args = service.adapter.CancelArgs(booking_code="BKS002", phone="0900000002")

    asked = service.cancel_booking(chat.say("huỷ buổi PT tối nay BKS002"), args)
    assert asked.status == "confirmation_required"
    assert "200.000đ" in asked.message and "duyệt" in asked.message  # 50% theo policy.yaml

    result = service.cancel_booking(chat.say("đồng ý"), args)
    assert result.status == "pending_approval"
    assert query(gym.db, "SELECT status FROM bookings WHERE code='BKS002'")[0] == "confirmed"
    pending = query(gym.db, "SELECT status FROM requests WHERE request_type='late_cancellation'")
    assert pending["status"] == "pending_review"


def test_gym_free_cancel_and_refusal(gym, gate):
    service = service_for("iron-viet-fitness", gym, gate)
    chat = Chat("iron-viet-fitness", "gym-free-cancel")
    args = service.adapter.CancelArgs(booking_code="BKS003", phone="0900000003")

    service.cancel_booking(chat.say("huỷ lịch yoga BKS003"), args)
    assert service.cancel_booking(chat.say("để mình nghĩ thêm"), args).status == "declined"
    assert query(gym.db, "SELECT status FROM bookings WHERE code='BKS003'")[0] == "confirmed"

    service.cancel_booking(chat.say("thôi huỷ giúp mình lịch BKS003 nhé"), args)
    done = service.cancel_booking(chat.say("ok"), args)
    assert done.status == "done"
    assert query(gym.db, "SELECT status FROM bookings WHERE code='BKS003'")[0] == "cancelled"
    statuses = [a.status for a in gate.history("iron-viet-fitness", "gym-free-cancel")]
    assert statuses == ["rejected", "executed"]


# ============================================================================ API lỗi


def test_unreachable_api_is_reported_without_inventing_state(gate):
    api = BusinessApiClient(f"http://127.0.0.1:{_free_port()}", backoff_seconds=0)
    service = build_booking_service("iron-viet-fitness", gate, api=api)
    result = service.list_available_slots(service.adapter.SlotQuery(date="2026-10-26"))
    assert result.status == "api_unavailable"
    assert "3 lần" in result.message
