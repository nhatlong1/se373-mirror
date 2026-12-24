"""Data of ONE simulated business, stored in SQLite.

Each business has 3 files in data/<workspace>/:
    meta.json    returned verbatim by GET /meta (BusinessMeta standard)
    policy.json  numeric business rules: booking / reschedule / cancel deadlines, fees, what needs approval (Policy)
    data.json    initial data: customers, orders, bookings, products, working schedule, the simulated "current" time

On first run (or when /_admin/reset is called), data.json is loaded into the SQLite file. After that every read /
write goes to SQLite, so written data survives a server restart. Each record is a row of the `records` table
(collection, key, JSON body); reset goes back to exactly data.json so scenarios are repeatable.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, Field

from business_api.contract import (
    Booking,
    BookingStatus,
    BusinessMeta,
    Order,
    RequestStatus,
    RequestSummary,
    RequestType,
)

DATA_DIR = Path(__file__).parent / "data"
DB_DIR = Path(__file__).parent / ".state"  # file SQLite lúc chạy, không commit


class Customer(BaseModel):
    phone: str
    full_name: str | None = None
    member_code: str | None = None


# ---------------------------------------------------------------- bản ghi nội bộ
# Giống model của chuẩn, chỉ khác: lưu SĐT thật (API che lại khi trả ra) và vài trường nội bộ.
class OrderRecord(Order):
    customer: Customer


class BookingRecord(Booking):
    customer: Customer
    schedule_id: str = Field(description="Khung lịch làm việc mà lịch này chiếm chỗ")
    extra: dict[str, str | int] = Field(default_factory=dict)
    reschedule_count: int = 0


class RequestRecord(RequestSummary):
    ref_code: str
    phone: str
    reason: str | None = None
    created_at: datetime
    change: dict = Field(default_factory=dict, description="Việc sẽ làm khi được duyệt")


class Product(BaseModel):
    sku: str
    name: str
    category: str | None = Field(None, description="id nhóm trong meta.product.categories")
    unit: str | None = None
    price_vnd: int
    lead_time_hours: int = 0
    note: str | None = None
    description: str | None = Field(None, description="Mô tả cho danh mục (list_products)")
    search_terms: str = Field("", description="Từ khoá thêm để tìm, vd loài hoa chính")
    stock: dict[str, int] = Field(description="location_id -> số lượng")


class ScheduleEntry(BaseModel):
    """A weekly recurring schedule slot: the Monday evening Zumba class, a coach's PT hours..."""

    id: str
    service_id: str
    label: str
    weekdays: list[int] = Field(description="0 = Thứ Hai ... 6 = Chủ Nhật")
    times: list[str] = Field(description="Giờ bắt đầu, vd ['09:00', '14:00']")
    duration_minutes: int = 60
    capacity: int = 1
    capacity_group: str | None = Field(
        None, description="Các khung cùng nhóm dùng chung sức chứa, vd chung 2 tư vấn viên"
    )
    location_id: str | None = None
    resource_id: str | None = None
    resource_name: str | None = None
    fee_vnd: int = 0


# Tên bảng logic -> (model, trường làm khoá)
COLLECTIONS: dict[str, tuple[type[BaseModel], str]] = {
    "customers": (Customer, "phone"),
    "orders": (OrderRecord, "code"),
    "bookings": (BookingRecord, "code"),
    "requests": (RequestRecord, "code"),
    "products": (Product, "sku"),
    "schedule": (ScheduleEntry, "id"),
}


# ---------------------------------------------------------------- luật nghiệp vụ dạng số liệu
class LateChange(StrEnum):
    """What to do when rescheduling close to the appointment (under reschedule_min_hours)."""

    DENY = "deny"  # từ chối
    APPROVAL = "approval"  # cho gửi yêu cầu, chờ nhân viên duyệt


class BookingRule(BaseModel):
    min_hours_ahead: float = 0
    max_days_ahead: int = 30
    reschedule_min_hours: float = 0
    late_reschedule: LateChange = LateChange.DENY
    max_reschedules: int | None = None
    cancel_free_hours: float = 0
    late_cancel_fee_vnd: int = 0
    late_cancel_fee_percent: int = Field(0, description="Phần trăm phí của buổi khi huỷ sát giờ")
    late_cancel_requires_approval: bool = False


class DepositTier(BaseModel):
    min_days: int
    refund_percent: int


class DepositRule(BaseModel):
    """Bookings with a deposit: the deposit refund depends on the days left until the date in extra[date_field]."""

    date_field: str
    tiers: list[DepositTier] = Field(description="Xếp từ min_days lớn tới nhỏ")
    requires_approval: bool = True
    rule_id: str | None = None


class RequestRule(BaseModel):
    auto_approve_max_vnd: int | None = Field(None, description="null = luôn cần nhân viên duyệt")


class Policy(BaseModel):
    booking_code_prefix: str
    request_code_prefix: str
    low_stock_at: int = Field(3, description="Còn từ số này trở xuống là 'sắp hết'")
    booking_rules: dict[str, BookingRule] = Field(description="Theo service_id; 'default' cho còn lại")
    deposit_refund: DepositRule | None = None
    request_rules: dict[RequestType, RequestRule] = Field(default_factory=dict)
    booking_status_labels: dict[BookingStatus, str]
    request_status_labels: dict[RequestStatus, str]


class Fault(BaseModel):
    """Simulate a fault on an endpoint, to test the platform's timeout / retry handling."""

    endpoint: str
    status: int | None = Field(500, description="Trả mã lỗi này; null = không lỗi, chỉ chậm")
    delay_seconds: float = 0
    times: int = Field(1, ge=1, description="Áp dụng cho bao nhiêu lần gọi kế tiếp")


# ---------------------------------------------------------------- kho dữ liệu SQLite
class Store:
    def __init__(self, workspace: str, db_path: str | Path | None = None, *, data_dir: Path = DATA_DIR) -> None:
        self.dir = data_dir / workspace
        self.meta = BusinessMeta.model_validate_json(self._read("meta.json"))
        self.policy = Policy.model_validate_json(self._read("policy.json"))
        self.faults: dict[str, Fault] = {}
        self.lock = threading.RLock()  # mỗi lúc một lệnh, các lệnh ghi không giẫm lên nhau
        if db_path is None:
            DB_DIR.mkdir(exist_ok=True)
            db_path = DB_DIR / f"{workspace}.db"
        self._db = sqlite3.connect(str(db_path), check_same_thread=False)
        self._db.executescript(
            "PRAGMA journal_mode=WAL;"
            "PRAGMA synchronous=NORMAL;"
            "CREATE TABLE IF NOT EXISTS records (collection TEXT NOT NULL, key TEXT NOT NULL,"
            " body TEXT NOT NULL, PRIMARY KEY (collection, key));"
            "CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);"
        )
        self._cache: dict[str, list] = {}  # bản đã đọc từ SQLite, xoá mỗi khi ghi
        if self._setting("now") is None:  # file SQLite mới: nạp dữ liệu ban đầu
            self.reset()

    def _read(self, name: str) -> str:
        return (self.dir / name).read_text(encoding="utf-8")

    def close(self) -> None:
        """Release the SQLite handle so an eval world's temp folder can be deleted (Windows locks files)."""
        with self.lock:
            self._db.close()

    def _setting(self, key: str) -> str | None:
        row = self._db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    # -------------------------------------------------------- nạp / reset
    def reset(self) -> None:
        """Clear everything, reload exactly data.json, clear simulated faults."""
        with self.lock, self._db:
            self._db.execute("DELETE FROM records")
            self._db.execute("DELETE FROM settings")
        self.faults.clear()
        self.load(json.loads(self._read("data.json")))

    def load(self, patch: dict) -> dict[str, int]:
        """Load a scenario: set the current time, add / replace records by key (code, sku, id, phone)."""
        counts = {}
        with self.lock, self._db:
            if "now" in patch:
                now = datetime.fromisoformat(str(patch["now"]))
                self._db.execute("INSERT OR REPLACE INTO settings VALUES ('now', ?)", (now.isoformat(),))
            for name, (model, _) in COLLECTIONS.items():
                for raw in patch.get(name, []):
                    self._write(name, model.model_validate(raw))
                if patch.get(name):
                    counts[name] = len(patch[name])
        self._cache.clear()
        return counts

    # -------------------------------------------------------- đọc / ghi chung
    @property
    def now(self) -> datetime:
        return datetime.fromisoformat(self._setting("now"))

    def all(self, collection: str) -> list:
        with self.lock:
            if collection not in self._cache:
                model = COLLECTIONS[collection][0]
                rows = self._db.execute("SELECT body FROM records WHERE collection = ? ORDER BY rowid", (collection,))
                self._cache[collection] = [model.model_validate_json(body) for (body,) in rows]
            return self._cache[collection]

    def save(self, collection: str, record: BaseModel) -> None:
        with self.lock, self._db:
            self._write(collection, record)
        self._cache.pop(collection, None)

    def _write(self, collection: str, record: BaseModel) -> None:
        key = getattr(record, COLLECTIONS[collection][1])
        self._db.execute(
            "INSERT OR REPLACE INTO records VALUES (?, ?, ?)",
            (collection, key, record.model_dump_json()),
        )

    def snapshot(self) -> dict:
        data = {name: [r.model_dump(mode="json") for r in self.all(name)] for name in COLLECTIONS}
        return {"now": self.now.isoformat(), **data}

    # -------------------------------------------------------- tra cứu
    def order(self, code: str, phone: str) -> OrderRecord | None:
        return _match(self.all("orders"), code, phone)

    def booking(self, code: str, phone: str | None = None) -> BookingRecord | None:
        return _match(self.all("bookings"), code, phone)

    def request(self, code: str) -> RequestRecord | None:
        return next((r for r in self.all("requests") if r.code == code.strip().upper()), None)

    def customer(self, phone: str) -> Customer | None:
        return next((c for c in self.all("customers") if c.phone == phone), None)

    def schedule_entry(self, entry_id: str) -> ScheduleEntry | None:
        return next((e for e in self.all("schedule") if e.id == entry_id), None)

    def location_name(self, location_id: str | None) -> str | None:
        return next((loc.name for loc in self.meta.locations if loc.id == location_id), None)

    def booked(self, entry: ScheduleEntry, start: datetime, exclude: str | None = None) -> list:
        """Bookings occupying this slot (including slots in the same capacity_group)."""
        same_group = {
            e.id
            for e in self.all("schedule")
            if e.id == entry.id or (entry.capacity_group and e.capacity_group == entry.capacity_group)
        }
        return [
            b
            for b in self.all("bookings")
            if b.schedule_id in same_group
            and b.start_at == start
            and b.status == BookingStatus.CONFIRMED
            and b.code != exclude
        ]

    def rule(self, service_id: str) -> BookingRule:
        rules = self.policy.booking_rules
        return rules.get(service_id) or rules.get("default") or BookingRule()

    def next_code(self, prefix: str, collection: str) -> str:
        """Next code with the same prefix, keeping the numeric length: TV2005 -> TV2006, BKS003 -> BKS004."""
        numbers = [r.code[len(prefix) :] for r in self.all(collection) if r.code.startswith(prefix)]
        numbers = [n for n in numbers if n.isdigit()]
        width = max((len(n) for n in numbers), default=3)
        return f"{prefix}{max((int(n) for n in numbers), default=0) + 1:0{width}d}"


def _match(records: list, code: str, phone: str | None):
    """Find by code; if phone is given, the booker's phone must match too (wrong code/phone both give None)."""
    code = code.strip().upper()
    return next(
        (r for r in records if r.code == code and (phone is None or r.customer.phone == phone)),
        None,
    )
